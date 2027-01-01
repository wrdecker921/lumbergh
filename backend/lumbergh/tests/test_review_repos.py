"""Per-repo review settings: defaults, bad files and fields, worktrees, the endpoint."""

import json
import logging
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumbergh import review_repos, ship_review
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
        "loop": False, "reviewer": "claude", "model": None, "final_reviewer": "claude",
        "final_model": "opus", "rounds": 3, "checks": True, "finish": "direct",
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
        ("model", "gpt"),
        ("model", ["opus"]),
        ("final_reviewer", "gemini"),
        ("final_model", None),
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
    monkeypatch.setattr(review_router.Path, "home", lambda: tmp_path)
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


PAGE = "http://localhost:8420"


@pytest.fixture
def page(tmp_path, monkeypatch):
    """Lumbergh's page on this machine, and session ``s`` in a repo of its own."""
    repo = tmp_path / "app"
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(review_router, "get_session_workdir", lambda _n: repo)
    app = FastAPI()
    app.include_router(review_router.router)
    client = TestClient(
        app, base_url=PAGE, client=("127.0.0.1", 5), headers={"origin": PAGE}
    )  # fmt: skip
    client.repo, client.app_ = str(repo.resolve()), app
    return client


def put(client, settings, **where):
    body = {**(where or {"session": "s"}), "settings": settings}
    return client.put("/api/review/repos", json=body)


def test_the_page_changes_one_repos_settings_and_nothing_else(config, page):
    other = {"loop": True, "reviewer": "claude", "rounds": 3, "checks": True, "finish": "pr"}
    config.write_text(json.dumps({"/other": other, "~/app": {"rounds": 2, "note": "mine"}}))
    got = put(page, {"loop": True, "model": "opus"}).json()
    assert got["repo"] == page.repo
    assert got["settings"] == {**review_repos.DEFAULTS, "loop": True, "model": "opus", "rounds": 2}
    assert json.loads(config.read_text()) == {
        "/other": other,
        "~/app": {"rounds": 2, "note": "mine", "loop": True, "model": "opus"},
    }
    assert page.get("/api/review/repos", params={"path": page.repo}).json()["settings"]["loop"]
    assert [p.name for p in config.parent.iterdir()] == ["repos.json"]


def test_a_first_setting_makes_the_file(config, page):
    assert put(page, {"finish": "pr"}, path=page.repo).status_code == 200
    assert json.loads(config.read_text()) == {page.repo: {"finish": "pr"}}


@pytest.mark.parametrize(
    "bad",
    [{"rounds": 9}, {"reviewer": "gemini"}, {"final_reviewer": "gemini"}, {"loop": 1}, {"x": 1}],
)
def test_a_bad_setting_saves_nothing(config, page, bad):
    assert put(page, {"checks": False, **bad}).status_code == 400
    assert not config.exists()


@pytest.mark.parametrize("text", ["{not json", "[]", "APP"])
def test_a_file_that_cant_be_used_is_left_alone(config, page, text):
    text = json.dumps({page.repo: "yes"}) if text == "APP" else text
    config.write_text(text)
    assert put(page, {"loop": True}).status_code == 409
    assert config.read_text() == text


def test_only_the_page_nearby_writes(config, page):
    def status(address="127.0.0.1", **headers):
        client = TestClient(page.app_, base_url=PAGE, client=(address, 5), headers=headers)
        return put(client, {"loop": True}).status_code

    assert status() == 403  # a script: curl, lb
    assert status(origin="https://elsewhere.example") == 403
    assert status(address="192.168.1.9", origin=PAGE) == 403
    assert status(origin=PAGE, **{"x-lumbergh-agent-token": "t"}) == 403
    assert status(origin=PAGE, **{"x-lumbergh-outside": "page"}) == 403
    assert not config.exists()
    assert status(origin=PAGE) == 200


def test_outside_git_there_is_nothing_to_set(page, tmp_path):
    (tmp_path / "plain").mkdir()
    where = str(tmp_path / "plain")
    assert page.get("/api/review/repos", params={"path": where}).status_code == 400
    assert put(page, {"loop": True}, path=where).status_code == 400


@pytest.mark.usefixtures("config")
def test_gemini_is_shown_but_cant_be_picked():
    for offered in review_repos.brands().values():
        assert [b["name"] for b in offered] == ["claude", "gemini"]
        assert offered[1]["blocked"] == "needs a sealed space first"


def test_the_final_reviewer_runs_on_the_model_set_for_lumberghs_repo(config, monkeypatch):
    seen = []
    done = subprocess.CompletedProcess([], 0, '{"result": "SHIP"}', "")
    monkeypatch.setattr(review_repos, "repo_of", lambda _w: "/lumbergh")
    monkeypatch.setattr(ship_review.subprocess, "run", lambda cmd, **_k: seen.append(cmd) or done)
    ship_review._run_reviewer("p", config.parent, ship_review._model())
    config.write_text(json.dumps({"/lumbergh": {"final_model": "sonnet"}}))
    ship_review._run_reviewer("p", config.parent, ship_review._model())
    assert [cmd[cmd.index("--model") + 1] for cmd in seen] == ["opus", "sonnet"]


@pytest.mark.parametrize(
    ("model", "line"),
    [("opus", "reviewer=claude opus"), ("haiku", "reviewer=claude haiku (default: opus)")],
)
def test_the_receipt_says_which_model_gave_the_verdict(tmp_path, monkeypatch, model, line):
    monkeypatch.setenv("LUMBERGH_SHIP_REVIEWS", str(tmp_path))
    monkeypatch.setattr(ship_review, "_model", lambda: model)
    monkeypatch.setattr(ship_review, "_git", lambda *_a, **_k: "a" * 40)
    monkeypatch.setattr(ship_review, "_review", lambda *_a: ("SHIP", "fine", 0.1))
    _verdict, text, _cost = ship_review.review("b", "t")
    assert text.splitlines()[0] == line
    assert (tmp_path / ("a" * 40)).read_text().splitlines()[2] == line
    assert ship_review.receipt("a" * 40, "a" * 40) == "SHIP"


def test_the_receipt_names_the_model_that_ran_when_the_setting_changes_meanwhile(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("LUMBERGH_SHIP_REVIEWS", str(tmp_path))
    setting, ran = ["haiku"], []

    def run(_prompt, _workdir, model):
        ran.append(model)
        setting[0] = "opus"  # changed on the page while it runs
        return "SHIP", 0.1

    monkeypatch.setattr(ship_review, "_model", lambda: setting[0])
    monkeypatch.setattr(ship_review, "_git", lambda *_a, **_k: "a" * 40)
    monkeypatch.setattr(ship_review, "_run_reviewer", run)
    ship_review.review("b", "t")
    assert ran == ["haiku"]
    receipt = (tmp_path / ("a" * 40)).read_text().splitlines()
    assert (receipt[0], receipt[2]) == ("SHIP", "reviewer=claude haiku (default: opus)")
