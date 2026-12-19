"""The workstation switch: the same build is the desktop's or the laptop's by one line in a
file, and the laptop neither shows nor serves the gripe system."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumbergh import gripe, workstation
from lumbergh.routers import gripe as gripe_router

GID = "20261218-000000-abcd"


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """Sets the file and the environment variable, as a fresh start would find them."""
    monkeypatch.setattr(workstation, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(gripe, "CONFIG_DIR", tmp_path)

    def start(file=None, env=None, config=True):
        path = tmp_path / "workstation.env"
        path.unlink(missing_ok=True)
        if file is not None:
            path.write_bytes(file.encode())
        if env is None:
            monkeypatch.delenv(workstation.VARIABLE, raising=False)
        else:
            monkeypatch.setenv(workstation.VARIABLE, env)
        cfg = tmp_path / "gripe.json"
        cfg.unlink(missing_ok=True)
        if config:
            inbox = tmp_path / "lb-inbox" / "gripes"
            (inbox.parent / "tickets").mkdir(parents=True, exist_ok=True)
            (inbox.parent / "tickets" / f"{GID}.md").write_text("# T\n")
            cfg.write_text(json.dumps({"mode": "local", "inbox": str(inbox)}))
        workstation.setting.cache_clear()

    yield start
    workstation.setting.cache_clear()


@pytest.mark.parametrize(
    ("file", "env", "expected"),
    [
        ("LUMBERGH_WORKSTATION=desktop\n", None, "desktop"),
        ("LUMBERGH_WORKSTATION=laptop\n", None, "laptop"),
        (None, None, "laptop"),
        ("", None, "laptop"),
        ("LUMBERGH_WORKSTATION=\n", None, "laptop"),
        ("LUMBERGH_WORKSTATION=server\n", None, "laptop"),
        ("SOMETHING_ELSE=desktop\n# LUMBERGH_WORKSTATION=desktop\n", None, "laptop"),
        # Typed by hand, on Windows too.
        ('\ufeffexport LUMBERGH_WORKSTATION = "Desktop"  # mine\r\n', None, "desktop"),
        # The environment wins over the file; an empty one says nothing.
        ("LUMBERGH_WORKSTATION=desktop\n", "laptop", "laptop"),
        ("LUMBERGH_WORKSTATION=laptop\n", "desktop", "desktop"),
        ("LUMBERGH_WORKSTATION=desktop\n", "nonsense", "laptop"),
        ("LUMBERGH_WORKSTATION=desktop\n", "", "desktop"),
    ],
)
def test_which_machine_this_is(machine, file, env, expected):
    machine(file, env)
    assert workstation.name() == expected
    assert workstation.is_desktop() is (expected == "desktop")


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(gripe_router.router)
    return TestClient(app, base_url="http://localhost", client=("127.0.0.1", 5))


def _calls():
    """Every gripe endpoint there is, so a new one is covered by being added."""
    for route in gripe_router.router.routes:
        for method in route.methods:
            path = route.path.replace("{gid}", GID).replace("{name}", "img-1.png")
            yield method, path.replace("{choice}", "keep")


def test_the_desktop_with_a_gripe_config_has_gripes(machine, client):
    machine("LUMBERGH_WORKSTATION=desktop\n")
    d = client.get("/api/gripe").json()
    assert (d["enabled"], d["local"]) == (True, True)
    assert client.get("/api/gripe/list").status_code == 200


@pytest.mark.parametrize(
    "start",
    [
        {"file": "LUMBERGH_WORKSTATION=laptop\n"},
        {"file": None},
        {"file": "LUMBERGH_WORKSTATION=desktop\n", "env": "laptop"},
        {"file": "LUMBERGH_WORKSTATION=desktop\n", "config": False},
    ],
    ids=["laptop", "no file", "laptop by environment", "desktop without a gripe config"],
)
def test_any_other_machine_shows_nothing_and_refuses_every_gripe_call(
    machine, client, tmp_path, start
):
    machine(**start)
    assert client.get("/api/gripe").json() == {
        "enabled": False,
        "pending": 0,
        "refused": None,
        "local": False,
        "needs": 0,
    }
    refused = [(m, p) for m, p in _calls() if (m, p) != ("GET", "/api/gripe")]
    assert len(refused) >= 7
    for method, path in refused:
        r = client.request(method, path, data={"note": "x"} if path == "/api/gripe" else None)
        assert r.status_code == 404, (method, path, r.text)
    assert not (tmp_path / "gripes").exists()  # nothing saved, nothing to send later
    assert not (tmp_path / "lb-inbox" / "requests").exists()
    assert gripe.send_pending() == {"sent": [], "waiting": [], "refused": []}


def _points_at_the_desktop(tmp_path):
    (tmp_path / "gripe.json").write_text(
        json.dumps({"mode": "ssh", "targets": ["me@100.64.0.1"], "host_label": "laptop"})
    )


@pytest.mark.parametrize("file", ["LUMBERGH_WORKSTATION=laptop\n", None], ids=["laptop", "no file"])
def test_a_laptop_that_names_the_desktop_can_send_and_nothing_else(
    machine, client, tmp_path, monkeypatch, file
):
    machine(file, config=False)
    _points_at_the_desktop(tmp_path)
    monkeypatch.setattr(gripe, "_send", lambda *_a: ("unreachable", "away"))
    d = client.get("/api/gripe").json()
    assert (d["enabled"], d["local"], d["needs"]) == (True, False, 0)
    r = client.post("/api/gripe", data={"note": "too dark"})
    assert (r.status_code, r.json()["sent"], r.json()["waiting"]) == (200, False, 1)
    assert client.get("/api/gripe").json()["pending"] == 1
    for method, path in _calls():
        if path != "/api/gripe":
            assert client.request(method, path).status_code == 404, (method, path)


def test_a_laptop_with_the_desktops_own_config_still_has_nothing(machine, client):
    """Copied over by mistake: no inbox is worked on there."""
    machine("LUMBERGH_WORKSTATION=laptop\n", config=True)
    assert client.get("/api/gripe").json()["enabled"] is False
