"""Protected worktrees can't be reaped, not even with force."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import lumbergh.routers.worktrees as wt_router
from lumbergh import worktree_protection as wp


@pytest.fixture(autouse=True)
def _store(monkeypatch, tmp_path):
    monkeypatch.setattr(wp, "STORE", tmp_path / "protected.json")


def test_the_servers_own_checkout_is_always_protected():
    assert wp.protection(wp.SERVER_CHECKOUT, [], None)["auto"] is True


def test_a_lumbergh_checkout_running_a_dev_server_is_protected(monkeypatch, tmp_path):
    repo = tmp_path / "lumbergh"
    monkeypatch.setattr(wp, "_server_repo", lambda: repo.resolve())
    vite = [{"pid": 1, "cmd": "npm exec vite --port 5173"}]

    assert wp.protection(tmp_path / "lumbergh-dev", vite, repo)["reason"].startswith(
        "a Lumbergh dev"
    )
    assert wp.protection(tmp_path / "lumbergh-dev", [], repo) is None
    assert wp.protection(tmp_path / "other-wt", vite, tmp_path / "other") is None


def test_manual_protection_round_trips(tmp_path):
    p = tmp_path / "kricanovo-wt" / "staging"
    wp.set_manual(p, True)
    assert wp.protection(p, [], None) == {"reason": "marked protected", "auto": False}
    wp.set_manual(p, False)
    assert wp.protection(p, [], None) is None


def test_reap_refuses_a_protected_worktree_even_with_force(monkeypatch):
    called = []
    monkeypatch.setattr(
        wt_router, "_protection", lambda *_a: {"reason": "marked protected", "auto": False}
    )
    monkeypatch.setattr(
        wt_router.worktrees, "reap", lambda *a, **_k: called.append(a) or {"status": "removed"}
    )
    app = FastAPI()
    app.include_router(wt_router.router)

    r = TestClient(app).post("/api/worktrees/reap", json={"path": "/x/staging", "force": True})

    assert r.status_code == 409
    assert "protected" in r.json()["detail"]
    assert called == []


def test_protect_endpoint_stores_the_mark(tmp_path):
    app = FastAPI()
    app.include_router(wt_router.router)
    path = str(tmp_path / "wt")
    TestClient(app).post("/api/worktrees/protect", json={"path": path, "protected": True})
    assert wp.protection(Path(path), [], None)["auto"] is False
