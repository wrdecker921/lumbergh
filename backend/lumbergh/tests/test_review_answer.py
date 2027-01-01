"""Billy's recorded answer to a review loop that waits for him: go, stop, pivot."""

import json
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumbergh import (
    hook_state,
    review,
    review_answer,
    review_auto,
    review_change,
    review_loop,
    review_repos,
)
from lumbergh.idle_detector import SessionState
from lumbergh.idle_monitor import idle_monitor
from lumbergh.routers import sessions, work
from lumbergh.tests.test_review_loop import FIXED, World

ASKS = FIXED.replace("NEEDS FROM BILLY: none", "NEEDS FROM BILLY:\n- keep the old API?")


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """Session ``a`` on branch ``x`` of a real repo; what is typed into it is kept."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (
        ["init", "-q", "-b", "x"],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "1"],
    ):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    class Desk:
        workdir = str(repo)
        typed: list = []
        state = SessionState.IDLE

    d = Desk()
    d.typed = []
    for module in (review_auto, review_change, review_repos, review):
        monkeypatch.setattr(module, "CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(review_loop, "_dir", lambda: tmp_path / "loops")
    monkeypatch.setattr(review_auto, "_start_worker", lambda: None)
    stored = {"a": {}, "worker": {}, "remote-control": {}}
    monkeypatch.setattr(sessions, "get_stored_sessions", lambda: stored)
    monkeypatch.setattr(sessions, "get_live_sessions", lambda: {"a": {}})
    monkeypatch.setattr(sessions, "get_session_workdir", lambda _n: repo)
    monkeypatch.setattr(idle_monitor, "live_targets", lambda: ["a"])
    monkeypatch.setattr(idle_monitor, "get_state", lambda _n: d.state)
    monkeypatch.setattr(review_answer.agent_restart, "restart_blocker", lambda _r: None)
    monkeypatch.setattr(
        review_answer, "send_text", lambda _r, line: bool(d.typed.append(line) or True)
    )
    review_auto.reset()
    review_loop.reset()
    review.reset()
    yield d
    review_auto.reset()
    review_loop.reset()
    review.reset()


def ended(desk, world, **kw):
    """A loop driven to its end, as a card shows it."""
    loop = review_loop.Loop("a", desk.workdir, "a", kw.pop("max_rounds", 3), 5.0, **kw)
    review_loop.drive(loop, world, scope=review.Scope())
    return loop


def carry_on(monkeypatch, world):
    """Billy's go waits in line; take its turn, in this thread, in ``world``."""
    monkeypatch.setattr(review_auto, "ports_for", lambda _loop: world)
    monkeypatch.setattr(review_loop, "_begin", review_loop.drive)
    return review_auto.tick()


def test_go_hands_the_open_question_back_with_his_words_and_the_loop_goes_on(desk, monkeypatch):
    world = World(
        reviews=[("fix first", 0.1), ("ship", 0.1)], answers=[(ASKS, True), (FIXED, True)]
    )
    world.clean_ship = True
    loop = ended(desk, world)
    assert review_loop.waits_for_billy(loop)
    got = review_answer.answer("a", "go", "drop the\nold API", "remote-control", "PC")
    assert (got["by"], got["from"], got["note"]) == ("remote-control", "PC", "drop the old API")
    assert not review_loop.waits_for_billy(loop)
    assert carry_on(monkeypatch, world) == "a"
    assert "after round 1 he said go: drop the old API" in world.handed[1]
    assert "drop the old API" in world.started[1]["note"]
    assert loop.reason.startswith("reviewer says ship after 2 rounds")
    assert len(loop.rounds) == 2  # the same loop, not a new one
    (kept,) = review_change.of(desk.workdir).answers
    assert (kept["answer"], kept["by"], kept["from"]) == ("go", "remote-control", "PC")
    assert kept["at"]


def test_go_after_every_finding_was_rejected_runs_the_next_review(desk, monkeypatch):
    wrong = FIXED.replace("confirmed - fixed in abc", "wrong - line 4 covers it")
    world = World(
        reviews=[("fix first", 0.1), ("ship", 0.1)],
        answers=[(wrong, False)],
        replies=[("R1: withdrawn - right", 0.01)],
        clean_ship=True,
    )
    loop = ended(desk, world)
    review_answer.answer("a", "go", None, "Billy", "card")
    carry_on(monkeypatch, world)
    assert (len(world.handed), len(world.started)) == (1, 2)
    assert loop.reason.startswith("reviewer says ship")


def test_go_on_an_unchanged_ship_accepts_it_without_another_review(desk, monkeypatch):
    disputed = FIXED.replace("confirmed - fixed in abc", "wrong - no")
    world = World([("ship", 0.1)], [(disputed, False)], replies=[("R1: stands - see line 4", 0)])
    loop = ended(desk, world)
    assert review_loop.waits_for_billy(loop)
    loop.rounds[-1]["work"] = review.work_id(desk.workdir)
    assert review_answer.answer("a", "go", None, "Billy", "card")["did"].startswith("accepted")
    assert review_auto.waiting() == []
    assert not review_loop.waits_for_billy(loop)
    monkeypatch.setattr(review, "work_id", lambda _w: "moved")
    loop.answer = None
    assert "carries on" in review_answer.answer("a", "go", None, "Billy", "card")["did"]


def test_stop_parks_it_until_a_go(desk):
    loop = ended(desk, World([("fix first", 0.1)], [(ASKS, True)]))
    review_answer.answer("a", "stop", None, "Billy", "card")
    assert review_loop.parked(loop)
    assert review_auto.waiting() == []
    with pytest.raises(review_answer.AnswerError, match="already stopped"):
        review_answer.answer("a", "stop", None, "Billy", "card")
    review_loop.reset()  # and over a restart
    assert review_loop.parked(review_loop.get("a"))
    review_answer.answer("a", "go", None, "Billy", "card")
    assert review_auto.waiting() == ["a"]
    with pytest.raises(review_answer.AnswerError, match="waits for its turn"):
        review_answer.answer("a", "go", None, "Billy", "card")


def test_pivot_sends_the_note_and_updates_the_goal(desk):
    loop = ended(desk, World([("fix first", 0.1)], [(ASKS, True)]))
    with pytest.raises(review_answer.AnswerError, match="needs a note"):
        review_answer.answer("a", "pivot", " ", "Billy", "card")
    review_answer.answer("a", "pivot", "only the CLI", "Billy", "card")
    (line,) = desk.typed
    assert "pivot. The goal is now: only the CLI" in line
    assert "/r/review-1.md" in line
    assert "\n" not in line
    told = review_change.goal(desk.workdir, "the PR's text")
    assert told.index("only the CLI") < told.index("the PR's text")
    assert not review_loop.waits_for_billy(loop)
    assert review_auto.waiting() == []  # it comes back when the session says queued


@pytest.mark.parametrize(
    ("state", "asked", "typed"),
    [
        (SessionState.BLOCKED, True, 1),  # its reply ended with NEEDS FROM BILLY
        (SessionState.BLOCKED, False, 0),  # a permission prompt: typing could approve it
        (SessionState.WORKING, False, 0),
    ],
)
def test_his_words_are_typed_only_where_they_are_an_answer(desk, monkeypatch, state, asked, typed):
    loop = ended(desk, World([("fix first", 0.1)], [(ASKS, True)]))
    desk.state = state
    monkeypatch.setattr(hook_state, "asked_in_reply", lambda _n: asked)
    if typed:
        review_answer.answer("a", "pivot", "x", "Billy", "card")
    else:
        with pytest.raises(review_answer.AnswerError, match="not recorded"):
            review_answer.answer("a", "pivot", "x", "Billy", "card")
        assert review_loop.waits_for_billy(loop)
        assert review_change.of(desk.workdir).goal is None
    assert len(desk.typed) == typed


def test_a_go_in_line_survives_a_restart_and_what_the_session_says(desk, monkeypatch):
    world = World([("fix first", 0.1), ("ship", 0.1)], [(ASKS, True), (FIXED, True)])
    ended(desk, world)
    review_answer.answer("a", "go", None, "Billy", "card")
    monkeypatch.setattr(review_repos, "of", lambda _r: ({"loop": True}, True))
    review_auto.on_stage("a", "building", 1.0)
    assert "about to carry on" in review_auto.on_stage("a", "queued", 2.0)
    review_auto._line.clear()
    review_loop.reset()
    review_auto.resume()
    assert review_auto.waiting() == ["a"]
    carry_on(monkeypatch, world)
    assert len(review_loop.get("a").rounds) == 2


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(work.router)
    monkeypatch.setattr(work.caller, "is_nearby", lambda _r: True)
    return TestClient(app, headers={"origin": "http://testserver"})


def test_an_answer_from_nobody_is_not_billys(desk, client):
    loop = ended(desk, World([("fix first", 0.1)], [(ASKS, True)]))
    script = TestClient(client.app)
    for headers in ({}, {"x-lumbergh-agent-token": "t"}, {"origin": "https://elsewhere.example"}):
        r = script.post("/api/sessions/a/answer", json={"answer": "go"}, headers=headers)
        assert r.status_code == 403
    assert review_loop.waits_for_billy(loop)


def test_the_endpoint_says_who_and_from_where(desk, client):
    loop = ended(desk, World([("fix first", 0.1)], [(ASKS, True)]))
    url = "/api/sessions/a/answer"
    for who in ("a", "worker"):  # a session can't approve its own loop, or another's
        r = client.post(url, json={"answer": "go", "as_session": who})
        assert r.status_code == 403
    assert client.post(url, json={"answer": "yes"}).status_code == 400
    assert review_loop.waits_for_billy(loop)
    r = client.post(url, json={"answer": "stop"})
    assert (r.json()["by"], r.json()["from"]) == ("Billy", "card")
    lb = {"X-Lumbergh-Agent-Token": "t"}
    r = client.post(url, json={"answer": "go", "as_session": "remote-control"}, headers=lb)
    assert (r.json()["by"], r.json()["from"]) == ("remote-control", "PC")
    assert [x["answer"] for x in review_change.of(desk.workdir).answers] == ["stop", "go"]


def test_the_endpoint_refuses_other_devices(desk, client, monkeypatch):
    ended(desk, World([("fix first", 0.1)], [(ASKS, True)]))
    monkeypatch.setattr(work.caller, "is_nearby", lambda _r: False)
    assert client.post("/api/sessions/a/answer", json={"answer": "go"}).status_code == 403


def test_lb_answer_sends_the_session_it_runs_in(monkeypatch, capsys):
    from lumbergh.agent_cli import main as cli
    from lumbergh.agent_cli import work as work_cli

    sent = []

    class Resp:
        status_code = 200

        def json(self):
            return {"session": "a", "answer": "go", "by": "bill", "from": "PC", "did": "ok"}

    monkeypatch.setenv("LUMBERGH_SESSION", "bill")
    monkeypatch.setattr(
        work_cli, "_request", lambda m, p, **kw: sent.append((m, p, kw["json"])) or Resp()
    )
    assert cli.main(["answer", "a", "go", "--note", "yes do", "--cap", "$4"]) == 0
    body = {"answer": "go", "note": "yes do", "cap": 4.0, "as_session": "bill"}
    assert sent == [("POST", "/api/sessions/a/answer", body)]
    assert "did: ok" in capsys.readouterr().out
    monkeypatch.delenv("LUMBERGH_SESSION")
    monkeypatch.setenv("TMUX_PANE", "%1")
    here = subprocess.CompletedProcess([], 0, "worker\n", "")
    monkeypatch.setattr(work_cli.subprocess, "run", lambda *_a, **_k: here)
    cli.main(["answer", "a", "go"])
    assert sent[-1][2]["as_session"] == "worker"
    assert cli.main(["answer", "a"]) == 2
    assert cli.main(["answer", "a", "go", "--cap", "lots"]) == 2


def test_a_blocked_reply_is_told_apart_from_a_prompt_over_a_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_state, "_path", None)
    monkeypatch.setattr(hook_state, "_states", {})
    monkeypatch.setattr(hook_state, "_asked", set())
    path = tmp_path / "hooks.json"
    path.write_text(json.dumps({"old": ["idle", 9e9]}))
    hook_state.load(path)
    hook_state.record("s", "PermissionRequest")
    assert not hook_state.asked_in_reply("s")
    hook_state.record("s", "Stop")
    hook_state.mark_waiting("s")
    hook_state._states.clear()
    hook_state._asked.clear()
    hook_state.load(path)
    assert hook_state.asked_in_reply("s")
    assert hook_state.current("old") is SessionState.IDLE
    hook_state.record("s", "PermissionRequest")
    assert not hook_state.asked_in_reply("s")
