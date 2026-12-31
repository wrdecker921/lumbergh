"""Per-repo review settings: defaults, bad files and fields, worktrees, the endpoint."""

import json
import logging
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumbergh import review_repos
from lumbergh.routers import review as review_router


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(review_repos, "CONFIG_DIR", tmp_path / "cfg")
    review_repos._logged.clear()
    (tmp_path / "cfg" / "review").mkdir(parents=True)
    return review_repos.config_file()


@pytest.mark.usefixtures("config")
def test_a_missing_file_means_the_defaults_and_the_log_says_so_once(caplog):
    with caplog.at_level(logging.WARNING, logger="lumbergh"):
        assert review_repos.of("/r") == (review_repos.DEFAULTS, True)
        review_repos.of("/r")
    assert [r.message for r in caplog.records] == [
        "review settings: no repos.json; using the defaults"
    ]
    assert review_repos.DEFAULTS == {
        "loop": False, "reviewer": "claude", "rounds": 3, "checks": True, "finish": "direct",
    }  # fmt: skip


@pytest.mark.parametrize("text", ["{not json", "[]", "\xff"])
def test_a_bad_file_means_the_defaults_and_is_not_usable(config, text, caplog):
    config.write_text(text, encoding="latin-1")
    with caplog.at_level(logging.WARNING, logger="lumbergh"):
        assert review_repos.of("/r") == (review_repos.DEFAULTS, False)
    assert "can't be used" in caplog.text


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("loop", "yes"),
        ("rounds", 0),
        ("rounds", 6),
        ("rounds", True),
        ("reviewer", "nobody"),
        ("reviewer", ["claude"]),
        ("checks", 1),
        ("finish", "ship"),
        ("finish", []),
    ],
)
def test_a_bad_field_falls_back_alone(config, field, value):
    good = {"loop": True, "rounds": 2, "checks": False, "finish": "pr"}
    config.write_text(json.dumps({"/r": {**good, field: value}}))
    settings, _ = review_repos.of("/r")
    assert settings == {**review_repos.DEFAULTS, **good, field: review_repos.DEFAULTS[field]}
    assert f"bad {field}" in review_repos.load()[1][0]


def test_a_bad_key_costs_only_itself(config):
    config.write_text(json.dumps({"~nosuchuser/app": {"loop": True}, "/r": {"loop": True}}))
    assert review_repos.of("/r")[0]["loop"] is True
    assert "~nosuchuser/app: not a folder" in review_repos.load()[1][0]


def test_a_worktree_uses_its_main_checkout(config, tmp_path, monkeypatch):
    repo, tree = tmp_path / "app", tmp_path / "trees" / "x"
    for args in (
        ["init", "-q", str(repo)],
        ["-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
         "--allow-empty", "-m", "a"],
        ["-C", str(repo), "worktree", "add", "-q", str(tree)],
    ):  # fmt: skip
        subprocess.run(["git", *args], check=True, capture_output=True)
    link = tmp_path / "link"  # as /home is to /var/home
    link.symlink_to(tmp_path)
    config.write_text(json.dumps({str(link / "app"): {"loop": True}}))
    assert review_repos.repo_of(str(tree)) == str(repo.resolve())
    assert review_repos.of(review_repos.repo_of(str(tree)))[0]["loop"] is True

    monkeypatch.setattr(review_router, "get_session_workdir", lambda _n: tree)
    app = FastAPI()
    app.include_router(review_router.router)
    client = TestClient(app)
    got = client.get("/api/review/repos", params={"session": "s"}).json()
    assert (got["repo"], got["settings"]["loop"], got["problems"]) == (str(repo), True, [])
    assert "settings" not in client.get("/api/review/repos").json()
    assert client.post("/api/review/repos", json={}).status_code == 405
