"""The work feed: its events, the SSE stream's opening snapshot, and `lb stage`."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumbergh import comms, said_stage, work_feed
from lumbergh.routers import work as work_router


def _item(name, stage="building", **kw):
    return {
        "item": name, "name": name, "kind": "code", "repo": "tidepool", "branch": name,
        "ticket": "TP-41", "state": "working", "stage": stage, "by": "derived", "note": None,
        "stage_at": None, "needs_you": {"on": False, "why": None},
        "problem": {"on": False, "why": None}, "blurb": "Building saved search", "rounds": 0,
        "review": {"running": False, "reviewer": None, "round": 0, "verdict": None, "findings": 0},
        **kw,
    }  # fmt: skip


def _session(name, role="item", **kw):
    return {
        "name": name, "kind": "code", "role": role, "repo": "tidepool", "parent": "tidepool",
        "branch": name, "ticket": "TP-41", "state": "working", "blurb": "Building saved search",
        **kw,
    }  # fmt: skip


def _picture(items=(), sessions=(), sends=()):
    return {
        "items": {i["name"]: i for i in items},
        "sessions": {s["name"]: s for s in sessions},
        "sends": {s["id"]: s for s in sends},
    }


def _send(sid, ended=None, why=None):
    return {"id": sid, "from": "pc", "to": "tp-41", "at": 5.0, "label": "other", "text": "",
            "ended_at": ended, "why": why}  # fmt: skip


def test_snapshot_shape():
    pic = _picture([_item("tp-41")], [_session("tp-41"), _session("bill", role="strip")], [
        _send("s1"), _send("s2", ended=9.0, why="receiver_idle"),
    ])  # fmt: skip
    work_feed.stamp_since(pic, work_feed.EMPTY, 100.0)
    snap = work_feed.snapshot(pic, 100.0)

    assert (snap["v"], snap["t"], snap["type"]) == (1, 100.0, "snapshot")
    (item,) = snap["items"]
    assert set(item) == {
        "item", "name", "kind", "repo", "branch", "ticket", "state", "stage", "by", "note",
        "since", "needs_you", "problem", "blurb", "rounds",
    }  # fmt: skip
    assert item["since"] == 100.0
    assert {s["name"]: s["role"] for s in snap["sessions"]} == {"tp-41": "item", "bill": "strip"}
    assert set(snap["sessions"][0]) == {
        "name", "kind", "role", "repo", "parent", "branch", "ticket", "state", "blurb",
    }  # fmt: skip
    assert [s["id"] for s in snap["sends"]] == ["s1"]  # only open sends
    json.dumps(snap)


def test_diff_emits_one_event_per_change():
    before = _picture([_item("tp-41")], [_session("tp-41"), _session("old")], [_send("s1")])
    after = _picture(
        [_item("tp-41", stage="review", needs_you={"on": True, "why": "waiting at a prompt"},
               review={"running": True, "reviewer": "claude", "round": 1, "verdict": None,
                       "findings": 0})],
        [_session("tp-41", state="blocked", blurb="Reviewing")],
        [_send("s1", ended=8.0, why="receiver_idle"), _send("s2")],
    )  # fmt: skip
    work_feed.stamp_since(after, before, 50.0)
    events = work_feed.diff(before, after, 50.0)

    types = [(e["type"], e.get("name") or e.get("item") or e.get("id")) for e in events]
    assert types == [
        ("session", "tp-41"),
        ("session", "old"),
        ("stage", "tp-41"),
        ("flag", "tp-41"),
        ("review", "tp-41"),
        ("blurb", "tp-41"),
        ("send_end", "s1"),
        ("send", "s2"),
    ]
    by_type = {e["type"]: e for e in events}
    assert by_type["stage"]["since"] == 50.0
    assert by_type["flag"] == {"v": 1, "t": 50.0, "type": "flag", "item": "tp-41",
                               "flag": "needs_you", "on": True, "why": "waiting at a prompt"}  # fmt: skip
    assert by_type["review"]["phase"] == "start"
    assert by_type["send_end"]["why"] == "receiver_idle"
    assert events[1]["state"] == "gone"
    assert all(e["v"] == 1 for e in events)


def test_since_holds_while_the_stage_does():
    a = _picture([_item("tp-41")])
    work_feed.stamp_since(a, work_feed.EMPTY, 10.0)
    b = _picture([_item("tp-41")])
    work_feed.stamp_since(b, a, 20.0)
    c = _picture([_item("tp-41", stage="review")])
    work_feed.stamp_since(c, b, 30.0)
    assert (b["items"]["tp-41"]["since"], c["items"]["tp-41"]["since"]) == (10.0, 30.0)


def test_review_end_event():
    run = {"running": True, "reviewer": "claude", "round": 2, "verdict": None, "findings": 0}
    end = {"running": False, "reviewer": "claude", "round": 2, "verdict": "fix", "findings": 3}
    events = work_feed.diff(
        _picture([_item("tp-41", review=run)]), _picture([_item("tp-41", review=end)]), 1.0
    )
    (e,) = [e for e in events if e["type"] == "review"]
    assert (e["phase"], e["round"], e["verdict"], e["findings"]) == ("end", 2, "fix", 3)


@pytest.fixture
def client(monkeypatch):
    pic = _picture([_item("tp-41")], [_session("tp-41")])
    hub = work_feed.Hub(gather_fn=lambda _now: pic, poll=0.05)
    monkeypatch.setattr(work_feed, "hub", hub)
    monkeypatch.setattr(work_router, "PING_SECONDS", 0.05)
    app = FastAPI()
    app.include_router(work_router.router)
    return TestClient(app)


def test_the_event_stream_opens_with_a_snapshot(client):
    with client.stream("GET", "/api/work/events") as resp:
        assert resp.headers["content-type"].startswith("text/event-stream")
        lines = resp.iter_lines()
        first = next(line for line in lines if line)
    assert first.startswith("data: ")
    event = json.loads(first[len("data: ") :])
    assert (event["v"], event["type"]) == (1, "snapshot")
    assert [i["item"] for i in event["items"]] == ["tp-41"]


def test_get_work_is_the_snapshot(client):
    body = client.get("/api/work").json()
    assert body["type"] == "snapshot"
    assert body["sessions"][0]["name"] == "tp-41"


def test_the_etag_middleware_lets_a_stream_through():
    """It hashes a GET body before replying, which would hold an endless stream forever."""
    from fastapi.responses import StreamingResponse

    from lumbergh.main import ETagMiddleware

    app = FastAPI()

    @app.get("/s")
    def s():
        return StreamingResponse(iter(["data: 1\n\n"]), media_type="text/event-stream")

    app.add_middleware(ETagMiddleware)
    resp = TestClient(app).get("/s")
    assert resp.text == "data: 1\n\n"
    assert "etag" not in resp.headers


@pytest.fixture
def stage_client(monkeypatch):
    import lumbergh.routers.sessions as sessions

    monkeypatch.setattr(sessions, "get_stored_sessions", lambda: {"tp-41": {"name": "tp-41"}})
    monkeypatch.setattr(sessions, "get_live_sessions", dict)
    app = FastAPI()
    app.include_router(work_router.router)
    comms.clear()
    yield TestClient(app, client=("127.0.0.1", 50000))
    comms.clear()


def test_say_a_stage(stage_client):
    sent = comms.record("pc", "tp-41")
    resp = stage_client.post(
        "/api/sessions/tp-41/stage",
        json={"stage": "fixing", "note": "Renaming after your answer", "needs_you": None},
    )
    assert resp.status_code == 200
    assert resp.json()["ended_sends"] == [sent["id"]]
    stored = said_stage.get("tp-41")
    assert (stored["stage"], stored["note"]) == ("fixing", "Renaming after your answer")
    assert comms.recent()[0]["why"] == comms.STAGE


def test_say_a_stage_refuses_nonsense(stage_client):
    assert stage_client.post("/api/sessions/tp-41/stage", json={"stage": "done"}).status_code == 400
    assert stage_client.post("/api/sessions/nope/stage", json={"stage": "ready"}).status_code == 404


def test_the_agent_token_covers_lb_stage_and_the_feed_only():
    from lumbergh.auth import _agent_token_covers

    assert _agent_token_covers("/api/sessions/tp-41/stage")
    assert _agent_token_covers("/api/work/events")
    assert _agent_token_covers("/api/work")
    assert not _agent_token_covers("/api/sessions/tp-41/git/push")
    assert not _agent_token_covers("/api/sessions/tp-41/stage/x")
    assert not _agent_token_covers("/api/workspace")
    assert _agent_token_covers("/api/comms")
    assert not _agent_token_covers("/api/comms/x")
    assert _agent_token_covers("/api/review/repos")
    assert not _agent_token_covers("/api/review/folder")


def test_gather_reads_real_session_facts(monkeypatch, tmp_path):
    """The impure half: stored sessions, the idle monitor, the said stage and comms, read
    into items, strip sessions and sends."""
    import subprocess

    import lumbergh.routers.sessions as sessions
    from lumbergh.idle_detector import SessionState
    from lumbergh.idle_monitor import idle_monitor

    repo = tmp_path / "tidepool"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    stored = {
        "tp-41-saved-search": {
            "name": "tp-41-saved-search", "type": "worktree", "workdir": str(repo),
            "worktree_parent_repo": str(repo), "worktree_branch": "tp-41-saved-search",
        },
        "bill": {"name": "bill", "type": "direct", "workdir": str(tmp_path)},
        "stopped": {"name": "stopped", "type": "direct", "workdir": str(tmp_path)},
    }  # fmt: skip
    monkeypatch.setattr(sessions, "get_stored_sessions", lambda: dict(stored))
    monkeypatch.setattr(
        sessions, "get_live_sessions", lambda: {"tp-41-saved-search": {}, "bill": {}}
    )
    monkeypatch.setitem(idle_monitor._states, "tp-41-saved-search", SessionState.BLOCKED)
    said_stage.say("tp-41-saved-search", "fixing", note="Fixing 2 findings")
    comms.clear()
    comms.record("bill", "tp-41-saved-search")

    pic = work_feed.gather()

    assert set(pic["sessions"]) == {"tp-41-saved-search", "bill"}
    assert pic["sessions"]["bill"]["role"] == "strip"
    item = pic["items"]["tp-41-saved-search"]
    assert (item["stage"], item["by"], item["blurb"]) == ("fixing", "said", "Fixing 2 findings")
    assert item["needs_you"] == {"on": True, "why": "waiting at a prompt"}
    assert item["ticket"] == "TP-41"
    assert [s["from"] for s in pic["sends"].values()] == ["bill"]
    comms.clear()


def _git(*args, cwd):
    import subprocess

    return subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=cwd, check=True, capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip


@pytest.fixture
def prod_and_branch(tmp_path, monkeypatch):
    """A prod repo and a worktree branched off it, with the git caches reset."""
    monkeypatch.setattr(work_feed, "_git_cache", {})
    monkeypatch.setattr(work_feed, "_patch_cache", {})
    prod = tmp_path / "prod"
    prod.mkdir()
    _git("init", "-q", "-b", "main", cwd=prod)
    _git("commit", "-q", "--allow-empty", "-m", "base", cwd=prod)
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", "-b", "feature", str(wt), cwd=prod)
    return prod, wt, _git("rev-parse", "HEAD", cwd=prod)


def _facts(wt, prod, _base):
    work_feed._git_cache.clear()
    return work_feed.git_facts(str(wt), str(prod))


def test_a_branch_with_no_work_of_its_own_is_not_shipped(prod_and_branch):
    prod, wt, base = prod_and_branch
    facts = _facts(wt, prod, base)
    assert (facts["own_work"], facts["shipped"]) == (False, False)


def test_a_branch_reset_to_a_newer_prod_is_not_shipped(prod_and_branch):
    """Its HEAD moved off base and prod contains it, but none of that is its own work."""
    prod, wt, base = prod_and_branch
    _git("commit", "-q", "--allow-empty", "-m", "someone else's ship", cwd=prod)
    _git("reset", "-q", "--hard", "main", cwd=wt)
    assert _facts(wt, prod, base)["shipped"] is False


def test_work_seen_on_the_branch_and_then_in_prod_is_shipped(prod_and_branch):
    prod, wt, base = prod_and_branch
    _git("commit", "-q", "--allow-empty", "-m", "the change", cwd=wt)
    seen = _facts(wt, prod, base)
    assert (seen["own_work"], seen["shipped"]) == (True, False)
    _git("merge", "-q", "--ff-only", "feature", cwd=prod)
    assert _facts(wt, prod, base)["shipped"] is True


def test_work_shipped_while_nobody_watched_is_shipped(prod_and_branch):
    """r4: shipped was known only if a board had seen the unshipped tip first."""
    prod, wt, base = prod_and_branch
    _git("commit", "-q", "--allow-empty", "-m", "the change", cwd=wt)
    _git("merge", "-q", "--ff-only", "feature", cwd=prod)
    assert _facts(wt, prod, base)["shipped"] is True


def test_a_merge_commit_ship_is_shipped(prod_and_branch):
    prod, wt, base = prod_and_branch
    _git("commit", "-q", "--allow-empty", "-m", "the change", cwd=wt)
    _git("commit", "-q", "--allow-empty", "-m", "prod moved", cwd=prod)
    _git("merge", "-q", "--no-ff", "-m", "merge", "feature", cwd=prod)
    assert _facts(wt, prod, base)["shipped"] is True


def test_abandoned_work_is_not_shipped(prod_and_branch):
    prod, wt, base = prod_and_branch
    _git("commit", "-q", "--allow-empty", "-m", "dropped", cwd=wt)
    _facts(wt, prod, base)
    _git("reset", "-q", "--hard", base, cwd=wt)
    assert _facts(wt, prod, base)["shipped"] is False


def test_a_worktree_reused_after_shipping_is_not_shipped(prod_and_branch):
    """Review r1: the remembered tip stayed in prod after the worktree moved on to the
    next task, so the new task showed as shipped (and vanished from the board)."""
    prod, wt, base = prod_and_branch
    _git("commit", "-q", "--allow-empty", "-m", "task one", cwd=wt)
    _facts(wt, prod, base)
    _git("merge", "-q", "--ff-only", "feature", cwd=prod)
    assert _facts(wt, prod, base)["shipped"] is True
    _git("commit", "-q", "--allow-empty", "-m", "someone else's ship", cwd=prod)
    _git("reset", "-q", "--hard", "main", cwd=wt)  # next task starts at prod
    assert _facts(wt, prod, base)["shipped"] is False


def test_the_server_never_waits_forever_for_a_stream_to_end(monkeypatch):
    """Review r1: uvicorn without timeout_graceful_shutdown waits on every open response;
    an open board's event stream never ends, so a restart (lb-update, a ship) hung."""
    import sys

    import uvicorn

    from lumbergh import cli

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda *_a, **kw: seen.update(kw))
    monkeypatch.setattr(sys, "argv", ["lumbergh", "--port", "8499"])
    cli.run()
    assert 0 < seen.get("timeout_graceful_shutdown", 0) <= 5


def test_lb_work_record_keeps_an_existing_file_when_the_server_is_down(tmp_path, monkeypatch):
    """Review r1: the file was opened (emptied) before the connection was made."""
    from lumbergh.agent_cli import main as lb
    from lumbergh.agent_cli import work as work_cli

    monkeypatch.setattr(work_cli, "BASE", "http://127.0.0.1:9")  # nothing listens
    rec = tmp_path / "rec.jsonl"
    rec.write_text('{"v":1}\n')
    assert lb.main(["work", "record", str(rec), "--seconds", "1"]) == 1
    assert rec.read_text() == '{"v":1}\n'


def test_lb_stage_and_work_have_help():
    from lumbergh.agent_cli import main as lb

    assert lb.main(["stage", "--help"]) == 0
    assert lb.main(["work", "--help"]) == 0
    assert lb.main(["stage"]) == 2


def test_a_send_that_ages_out_of_the_log_still_ends():
    """r2: comms.recent drops sends after 30 min; an open one vanished with no send_end."""
    events = work_feed.diff(_picture(sends=[_send("s1")]), _picture(), 10.0)
    assert [(e["type"], e["id"], e["why"]) for e in events] == [("send_end", "s1", "expired")]


def test_time_in_stage_survives_closing_and_reopening_the_board():
    """r3: the hub forgot its picture when the last viewer left, so every card's time in
    stage restarted at 0s on the next open."""
    calls = {"n": 0}

    def gather(_now):
        calls["n"] += 1
        return _picture([_item("tp-41")], [_session("tp-41")])

    hub = work_feed.Hub(gather_fn=gather, poll=0.01)

    async def run():
        snap, q = await hub.subscribe()
        first = snap["items"][0]["since"]
        hub.unsubscribe(q)
        await asyncio.sleep(0.05)  # the poller notices nobody listens and stops
        snap2, q2 = await hub.subscribe()
        hub.unsubscribe(q2)
        return first, snap2["items"][0]["since"]

    import asyncio

    first, again = asyncio.run(run())
    assert first == again


def test_first_sight_falls_back_to_when_the_state_began():
    pic = _picture([_item("tp-41", state_since=500.0)])
    work_feed.stamp_since(pic, work_feed.EMPTY, 900.0)
    assert pic["items"]["tp-41"]["since"] == 500.0


def test_lb_work_record_stops_at_its_deadline_on_a_quiet_feed(tmp_path, monkeypatch):
    """r3: --seconds was checked only when a line arrived (a quiet feed: every 15s)."""
    import http.server
    import threading
    import time

    from lumbergh.agent_cli import work as work_cli

    class Quiet(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b'data: {"v":1,"t":1,"type":"snapshot"}\n\n')
            self.wfile.flush()
            time.sleep(10)  # then nothing

        def log_message(self, *_a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(work_cli, "BASE", f"http://127.0.0.1:{server.server_address[1]}")
    rec = tmp_path / "rec.jsonl"
    started = time.monotonic()
    try:
        assert work_cli.run_work(["record", str(rec)], {"--seconds": "1"}) == 0
    finally:
        server.shutdown()
    assert time.monotonic() - started < 4
    assert rec.read_text().count("\n") == 1


def test_ctrl_c_ends_a_recording_with_its_summary(tmp_path, monkeypatch):
    from lumbergh.agent_cli import work as work_cli

    class Resp:
        status_code = 200

        def iter_lines(self):
            yield 'data: {"v":1,"t":1,"type":"snapshot"}'

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    real_join = work_cli.threading.Thread.join

    def join(self, _timeout=None):
        real_join(self, 0.2)
        raise KeyboardInterrupt

    monkeypatch.setattr(work_cli.httpx, "stream", lambda *_a, **_k: Resp())
    monkeypatch.setattr(work_cli.threading.Thread, "join", join)
    rec = tmp_path / "rec.jsonl"
    assert work_cli._record(rec, None) == (1, None)


def test_a_stage_that_changed_while_the_board_was_closed_keeps_its_evidence_time():
    """r4: reopened hours later, a review that finished meanwhile showed "0s"."""
    old = _picture([_item("tp-41", stage="review")])
    work_feed.stamp_since(old, work_feed.EMPTY, 1000.0)
    later = _picture([_item("tp-41", stage="fixing", stage_at=2000.0)])
    work_feed.stamp_since(later, old, 9000.0)
    assert later["items"]["tp-41"]["since"] == 2000.0
    # Evidence older than the last stamp can't be when it changed: then it is now.
    stale = _picture([_item("tp-41", stage="ready", stage_at=500.0)])
    work_feed.stamp_since(stale, later, 9500.0)
    assert stale["items"]["tp-41"]["since"] == 9500.0


def test_hooks_keep_the_answer_with_no_board_open(monkeypatch):
    """r4: answers were noted only while a board listened. The hook endpoint, which always
    runs, now keeps the asking turn's end and the next prompt with the session."""
    import lumbergh.routers.agent as agent
    from lumbergh import work_state as ws

    monkeypatch.setattr(agent, "_live_names", lambda: ["tp-ans"])
    app = FastAPI()
    app.include_router(agent.router)
    client = TestClient(app)
    hook = "/api/agent/sessions/tp-ans/hook-event"

    said_stage.say("tp-ans", "fixing", needs_you="OK to rename?")
    client.post(hook, json={"hook_event_name": "PostToolUse"})  # still the asking turn
    asked = said_stage.get("tp-ans")
    assert not asked.get("turn_ended_at")
    unanswered = {"name": "tp-ans", "said": asked, "prompt_at": said_stage.prompt_at("tp-ans")}
    assert ws.derive(unanswered, asked["at"] + 1)["needs_you"]["on"] is True

    client.post(hook, json={"hook_event_name": "Stop", "last_message": "Need you: rename?"})
    client.post(hook, json={"hook_event_name": "UserPromptSubmit", "prompt": "yes"})
    client.post(hook, json={"hook_event_name": "Stop", "last_message": "Renamed."})
    f = {
        "name": "tp-ans",
        "said": said_stage.get("tp-ans"),
        "prompt_at": said_stage.prompt_at("tp-ans"),
    }
    assert ws.derive(f, f["prompt_at"] + 1)["needs_you"]["on"] is False


def _change(wt, name, text):
    (wt / name).write_text(text)
    _git("add", name, cwd=wt)
    _git("commit", "-q", "-m", f"change {name}", cwd=wt)


def test_a_rebased_ship_is_shipped(prod_and_branch):
    """The branch's commits reached prod as new commits (rebased onto a newer prod)."""
    prod, wt, base = prod_and_branch
    _change(wt, "a.txt", "a\n")
    _change(wt, "b.txt", "b\n")
    _git("commit", "-q", "--allow-empty", "-m", "prod moved", cwd=prod)
    for sha in reversed(_git("log", "--format=%H", "-n2", cwd=wt).split()):
        _git("cherry-pick", sha, cwd=prod)
    assert _facts(wt, prod, base)["shipped"] is True


def test_a_squashed_ship_is_shipped(prod_and_branch):
    prod, wt, base = prod_and_branch
    _change(wt, "a.txt", "a\n")
    _change(wt, "b.txt", "b\n")
    (prod / "other.txt").write_text("x\n")
    _git("add", "other.txt", cwd=prod)
    _git("commit", "-q", "-m", "prod moved", cwd=prod)
    _git("merge", "-q", "--squash", "feature", cwd=prod)
    _git("commit", "-q", "-m", "squashed feature", cwd=prod)
    assert _facts(wt, prod, base)["shipped"] is True


def test_part_of_the_work_in_prod_is_not_shipped(prod_and_branch):
    prod, wt, base = prod_and_branch
    _change(wt, "a.txt", "a\n")
    _git("cherry-pick", _git("rev-parse", "HEAD", cwd=wt), cwd=prod)
    _change(wt, "b.txt", "b\n")  # not in prod
    facts = _facts(wt, prod, base)
    assert (facts["shipped"], facts["own_work"]) == (False, True)


def test_different_work_with_the_same_files_is_not_shipped(prod_and_branch):
    prod, wt, base = prod_and_branch
    _change(wt, "a.txt", "mine\n")
    (prod / "a.txt").write_text("theirs\n")
    _git("add", "a.txt", cwd=prod)
    _git("commit", "-q", "-m", "their a", cwd=prod)
    assert _facts(wt, prod, base)["shipped"] is False


def test_a_squash_shipped_worktree_reset_for_its_next_task_is_not_shipped(prod_and_branch):
    prod, wt, base = prod_and_branch
    _change(wt, "a.txt", "a\n")
    _git("merge", "-q", "--squash", "feature", cwd=prod)
    _git("commit", "-q", "-m", "squashed", cwd=prod)
    assert _facts(wt, prod, base)["shipped"] is True
    _git("reset", "-q", "--hard", "main", cwd=wt)
    assert _facts(wt, prod, base)["shipped"] is False


def test_a_needs_you_event_carries_its_files():
    ask = {"on": True, "why": "this layout?", "attach": ["/m/a.png"]}
    more = {**ask, "attach": ["/m/a.png", "/m/b.png"]}
    was, now, later = (_picture([_item("tp-41", needs_you=n)]) for n in (
        {"on": False, "why": None}, ask, more))  # fmt: skip
    (event,) = work_feed.diff(was, now, 1.0)
    assert (event["type"], event["on"], event["attach"]) == ("flag", True, ["/m/a.png"])
    (event,) = work_feed.diff(now, later, 2.0)
    assert event["attach"] == more["attach"]
    assert work_feed.snapshot(later, 3.0)["items"][0]["needs_you"] == more


def test_say_a_stage_with_files(stage_client):
    def post(**body):
        return stage_client.post("/api/sessions/tp-41/stage", json={"stage": "building", **body})

    assert post(needs_you="this one?", attach=["/m/a.png"]).json()["attach"] == ["/m/a.png"]
    assert said_stage.get("tp-41")["attach"] == ["/m/a.png"]
    assert post(attach=["/m/a.png"]).status_code == 400
    assert post(needs_you="x", attach=["a.png"]).status_code == 400


def test_saying_queued_reports_the_review_and_survives_its_failure(stage_client, monkeypatch):
    from lumbergh import review_auto

    monkeypatch.setattr(review_auto, "on_stage", lambda *_a: "review loop queued, 0 ahead of it")
    url = "/api/sessions/tp-41/stage"
    assert stage_client.post(url, json={"stage": "queued"}).json()["review"].startswith("review")

    def boom(*_a):
        raise RuntimeError("no git")

    monkeypatch.setattr(review_auto, "on_stage", boom)
    resp = stage_client.post(url, json={"stage": "queued"})
    assert (resp.status_code, resp.json()["stage"]) == (200, "queued")
    assert "no git" in resp.json()["review"]


def test_lb_stage_sends_each_attached_file_by_full_path(tmp_path, monkeypatch, capsys):
    import httpx

    from lumbergh.agent_cli import main as cli
    from lumbergh.agent_cli import work as work_cli

    sent = {}

    def request(_method, _path, json, **_kw):
        sent.update(json)
        return httpx.Response(200, json={"session": "s", "review": None, **json})

    monkeypatch.setattr(work_cli, "_request", request)
    monkeypatch.chdir(tmp_path)
    for name in ("a.png", "b.png"):
        (tmp_path / name).write_text("x")
    ask = ["stage", "s", "building", "--needs-you", "which?"]
    assert cli.main([*ask, "--attach", "a.png", "--attach", str(tmp_path / "b.png")]) == 0
    assert sent["attach"] == [str(tmp_path / "a.png"), str(tmp_path / "b.png")]
    assert cli.main([*ask, "--attach", "missing.png"]) == 2
    assert cli.main(["stage", "s", "building", "--attach", "a.png"]) == 2
    assert "--needs-you" in capsys.readouterr().out


@pytest.mark.parametrize("how", ["said while idle", "interrupted"])
def test_one_reply_answers_a_question_no_stop_followed(monkeypatch, how):
    """neon r1: with no Stop after the question, Billy's reply left it up, and the Stop of the
    turn that dealt with his reply made it stick until a second prompt."""
    import lumbergh.routers.agent as agent
    from lumbergh import work_state as ws
    from lumbergh.idle_detector import SessionState

    name = f"tp-{how.split()[0]}"
    state = {"now": SessionState.WORKING}
    monkeypatch.setattr(agent, "_live_names", lambda: [name])
    monkeypatch.setattr(agent.idle_monitor, "get_state", lambda _n: state["now"])
    app = FastAPI()
    app.include_router(agent.router)
    client = TestClient(app)

    def hook(event, **kw):
        client.post(f"/api/agent/sessions/{name}/hook-event", json={"hook_event_name": event, **kw})

    def asks():
        f = {"name": name, "said": said_stage.get(name), "prompt_at": said_stage.prompt_at(name)}
        return ws.derive(f, f["said"]["at"] + 60)["needs_you"]["on"]

    hook("UserPromptSubmit", prompt="build it")
    if how == "said while idle":
        hook("Stop", last_message="Done.")
        said_stage.say(name, "building", needs_you="this layout?")
    else:
        said_stage.say(name, "building", needs_you="this layout?")
        hook("UserPromptSubmit", prompt="queued by another session, mid-turn")
        assert asks()
        state["now"] = SessionState.IDLE  # Esc: the turn is over and no Stop comes
    assert asks()
    hook("UserPromptSubmit", prompt="yes, that one")
    assert not asks()
    hook("Stop", last_message="Done.")
    assert not asks()


@pytest.mark.parametrize("slow", ["merge-base", "log", "patch-id"])
def test_a_git_timeout_is_not_remembered_as_not_shipped(prod_and_branch, monkeypatch, slow):
    """neon r1: one slow `git log -p` left a squashed ship unshipped until a restart."""
    prod, wt, _base = prod_and_branch
    _change(wt, "a.txt", "a")
    head = _git("rev-parse", "HEAD", cwd=wt)
    real, real_ids = work_feed._git, work_feed._patch_ids
    monkeypatch.setattr(work_feed, "_git", lambda r, *a: None if a[0] == slow else real(r, *a))
    if slow == "patch-id":
        monkeypatch.setattr(work_feed, "_patch_ids", lambda *_a: None)
    _change(prod, "b.txt", "b")
    tip = _git("rev-parse", "HEAD", cwd=prod)
    assert work_feed._shipped_as_patches(str(prod), head, tip) is False
    assert (head, tip) not in work_feed._patch_cache
    monkeypatch.setattr(work_feed, "_git", real)
    monkeypatch.setattr(work_feed, "_patch_ids", real_ids)
    work_feed._shipped_as_patches(str(prod), head, tip)
    assert (head, tip) in work_feed._patch_cache


def test_a_device_on_the_network_can_say_queued_but_starts_no_loop(stage_client, monkeypatch):
    from lumbergh import review_auto

    started = []
    monkeypatch.setattr(review_auto, "on_stage", lambda *a: started.append(a))
    url = "/api/sessions/tp-41/stage"
    for address, outside in (("192.168.1.9", {}), ("127.0.0.1", {"x-lumbergh-outside": "lan"})):
        client = TestClient(stage_client.app, client=(address, 50000))
        got = client.post(url, json={"stage": "queued"}, headers=outside).json()
        assert got["review"].startswith("no review loop")
    assert not started
    client = TestClient(stage_client.app, client=("100.64.1.2", 50000))
    client.post(url, json={"stage": "queued"})
    assert len(started) == 1


@pytest.mark.parametrize("cause", ["outside", "error"])
@pytest.mark.parametrize(("loop_on", "in_line"), [(True, False), (True, True), (False, False)])
def test_a_queued_with_no_review_to_come_leaves_the_card(
    stage_client, monkeypatch, cause, loop_on, in_line
):
    """ship review: these two refusals told the caller but left the card in queued. Where
    `loop` is off queued is only a said stage, and one already in line still has its place."""
    import lumbergh.routers.sessions as sessions
    from lumbergh import review_auto, review_repos

    def broken(*_a):
        raise RuntimeError("no git")

    monkeypatch.setattr(sessions, "get_session_workdir", lambda _n: "/w")
    monkeypatch.setattr(review_repos, "repo_of", lambda w: w)
    monkeypatch.setattr(review_repos, "of", lambda _r: ({"loop": loop_on}, True))
    monkeypatch.setattr(review_auto, "waiting", lambda: ["tp-41"] if in_line else [])
    monkeypatch.setattr(review_auto, "on_stage", broken)
    address = "192.168.1.9" if cause == "outside" else "127.0.0.1"
    client = TestClient(stage_client.app, client=(address, 50000))
    assert client.post("/api/sessions/tp-41/stage", json={"stage": "queued"}).status_code == 200
    assert bool(said_stage.get("tp-41").get("refused")) is (loop_on and not in_line)


def test_a_file_that_is_not_utf8_does_not_hide_the_card(prod_and_branch):
    """ship review 1: git prints a Latin-1 file as it is; decoding it raised, and the
    session was left out of the board."""
    prod, wt, base = prod_and_branch
    for repo, name in ((prod, "theirs.txt"), (wt, "mine.txt")):
        (repo / name).write_bytes("caf\u00e9\n".encode("latin-1"))
        _git("add", name, cwd=repo)
        _git("commit", "-q", "-m", name, cwd=repo)
    assert _facts(wt, prod, base)["own_work"] is True
    _git("merge", "-q", "--squash", "feature", cwd=prod)
    _git("commit", "-q", "-m", "squashed", cwd=prod)
    assert _facts(wt, prod, base)["shipped"] is True
