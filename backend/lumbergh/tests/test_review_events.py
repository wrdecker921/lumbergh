"""Reviewer runs, their hand-back and Billy's answers on the work feed."""

import contextlib
import json
import os
import subprocess
import time

import pytest

from lumbergh import (
    comms,
    review,
    review_answer,
    review_auto,
    review_events,
    review_loop,
    review_memory,
    ship_review,
    work_feed,
    work_scrub,
)
from lumbergh.routers import review as review_router
from lumbergh.tests.test_review_change import commit, desk, git, restart  # noqa: F401

FIX = """## Verdict
**fix first**

## Findings
R1. **blocker** - secret_plan.py:4 - drops the last row
R2. **verify** - secret_plan.py:9 - may be slow
R3. **nit** - secret_plan.py:12 - a typo
"""
SHIP = "## Verdict\n**ship**\n\n## Findings\nNone.\n"
USED = {
    "input_tokens": 10,
    "cache_creation_input_tokens": 200,
    "cache_read_input_tokens": 3000,
    "output_tokens": 45,
}
TOLD = {"input": 3210, "output": 45}


class Claude:
    """What each ``claude -p`` answers: a review, a whole JSON reply, or an exception."""

    def __init__(self, home, real):
        self.home, self.real = home, real
        self.replies: list = []
        self.total = 0.0
        self.meanwhile = lambda: None

    def run(self, cmd, **kw):
        if cmd[0] != "claude":
            return self.real(cmd, **kw)
        self.meanwhile()
        said = self.replies.pop(0)
        if isinstance(said, BaseException):
            raise said
        if isinstance(said, subprocess.CompletedProcess):
            return said
        flag = "--resume" if "--resume" in cmd else "--session-id"
        if flag in cmd:
            path = self.home / "projects" / "-wt" / f"{cmd[cmd.index(flag) + 1]}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("turn\n")
        if "--resume" not in cmd:
            self.total = 0.0
        self.total += 0.4  # a resumed conversation reports all of its runs
        out = {"result": said, "total_cost_usd": self.total, "usage": USED}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")


@pytest.fixture
def claude(desk, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.delenv("LUMBERGH_SESSION", raising=False)
    monkeypatch.setattr(review_memory, "CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(review_loop, "POLL_SECONDS", 0.01)
    c = Claude(tmp_path / "claude", subprocess.run)
    monkeypatch.setattr(review.subprocess, "run", c.run)

    def hand_back(key, _session, _prompt):  # the session fixes R1 and answers
        commit(desk.wt, f"fix{time.monotonic_ns()}")
        job = review.get(key)
        job.answers = [{"id": "R1", "verdict": "confirmed", "evidence": "fixed"}]
        job.state = "answered"

    monkeypatch.setattr(
        review_auto,
        "ports_for",
        lambda _loop: review_loop.LivePorts(hand_back, run_checks=False, model="opus"),
    )
    comms.clear()
    yield c
    comms.clear()


def picture():
    return {**work_feed.EMPTY, "runs": review_events.runs(), "answers": review_events.answers()}


def events_since(before):
    return [
        {k: v for k, v in e.items() if k not in ("v", "t")}
        for e in work_feed.diff(before, picture(), 5.0)
    ]


def test_a_loop_tells_the_start_and_end_of_each_round(desk, claude):  # noqa: F811
    claude.replies = [FIX, SHIP]
    before = picture()
    desk.queued()
    assert review_loop.get("a").reason.startswith("reviewer says ship")
    start1, end1, start2, end2 = events_since(before)
    one, two = start1["run_id"], start2["run_id"]
    assert one != two
    same = {"type": "review_run", "session": "a", "repo": "repo", "branch": "x",
            "reviewer": "loop", "model": "opus"}  # fmt: skip
    assert start1 == {**same, "run_id": one, "round": 1, "resumed": False}
    assert start2 == {**same, "run_id": two, "round": 2, "resumed": True}
    for end in (end1, end2):
        assert 0 <= end.pop("duration_s") < 30
    used = {"type": "review_run_end", "state": "done", "cost_usd": 0.4, "round_cap": 3,
            "tokens_in": TOLD["input"], "tokens_out": TOLD["output"]}  # fmt: skip
    assert end1 == {**used, "run_id": one, "verdict": "FINDINGS", "must_fix": 2, "nits": 1,
                    "change_cost_usd": 0.4, "change_rounds": 1}  # fmt: skip
    assert end2 == {**used, "run_id": two, "verdict": "CLEAN", "must_fix": 0, "nits": 0,
                    "change_cost_usd": 0.8, "change_rounds": 2}  # fmt: skip


def test_events_never_say_what_a_review_found(desk, claude):  # noqa: F811
    git(desk.wt, "checkout", "-q", "--detach")
    claude.replies = [FIX, SHIP]
    desk.queued()
    events = events_since(work_feed.EMPTY)
    assert len(events) == 4
    assert events[0]["branch"] is None  # its name for the record holds a folder
    text = json.dumps(events)
    for secret in ("secret_plan", "drops", "typo", "work1", str(desk.wt), str(desk.repo)):
        assert secret not in text


def test_a_running_one_is_in_the_snapshot_and_its_end_is_told_once(desk, claude):  # noqa: F811
    claude.replies = [SHIP]
    seen = []
    claude.meanwhile = lambda: seen.append(picture())
    desk.queued()
    (start,) = work_feed.snapshot(seen[0], 1.0)["review_runs"]
    assert (start["session"], start["round"]) == ("a", 1)
    assert [e["type"] for e in events_since(seen[0])] == ["review_run_end"]
    assert events_since(picture()) == []
    assert work_feed.snapshot(picture(), 1.0)["review_runs"] == []


GONE = subprocess.CompletedProcess([], 1, "", "No conversation found with session ID: x")
BROKE = subprocess.CompletedProcess(
    [], 1, json.dumps({"is_error": True, "total_cost_usd": 1.2, "usage": USED}), ""
)


@pytest.mark.parametrize(
    ("reply", "state", "cost", "tokens"),
    [
        (subprocess.TimeoutExpired("claude", 1), "timeout", None, None),
        (subprocess.CompletedProcess([], 1, "boom", ""), "failed", None, None),
        (BROKE, "failed", 1.2, TOLD["input"]),
    ],
)
def test_one_that_gives_no_review_has_no_verdict(desk, claude, reply, state, cost, tokens):  # noqa: F811
    claude.replies = [reply]
    desk.queued()
    _start, end = events_since(work_feed.EMPTY)
    assert (end["state"], end["cost_usd"], end["tokens_in"]) == (state, cost, tokens)
    assert (end["verdict"], end["must_fix"], end["nits"]) == (None, None, None)
    assert (end["change_cost_usd"], end["change_rounds"]) == (cost or 0.0, 0)


def test_a_review_that_cant_be_saved_is_a_failed_run(desk, claude, monkeypatch):  # noqa: F811
    def full(*_a):
        raise OSError("disk full")

    monkeypatch.setattr(review, "_save", full)
    claude.replies = [SHIP]
    desk.queued()
    _start, end = events_since(work_feed.EMPTY)
    assert (end["state"], end["verdict"], end["cost_usd"]) == ("failed", None, 0.4)


def test_a_lost_conversation_is_a_failed_run_and_then_a_fresh_one(desk, claude):  # noqa: F811
    claude.replies = [FIX, GONE, SHIP]
    desk.queued()
    told = [(e["type"], e.get("resumed"), e.get("state")) for e in events_since(work_feed.EMPTY)]
    assert told == [
        ("review_run", False, None),
        ("review_run_end", None, "done"),
        ("review_run", True, None),
        ("review_run_end", None, "failed"),
        ("review_run", False, None),
        ("review_run_end", None, "done"),
    ]


def test_one_the_loop_no_longer_waits_for_still_ends(desk, claude):  # noqa: F811
    claude.replies = [SHIP]

    def stopped():
        review_loop.request_stop("a")
        time.sleep(0.2)

    claude.meanwhile = stopped
    desk.queued()
    assert review_loop.get("a").reason == "stopped by you"
    for _ in range(100):
        (run,) = review_events.runs().values()
        if run["end"]:
            break
        time.sleep(0.05)
    assert (run["end"]["state"], run["end"]["cost_usd"]) == ("done", 0.4)


@pytest.mark.parametrize("how", ["gone", "its number taken by another"])
def test_a_restart_in_the_middle_is_told_as_interrupted(desk, claude, how):  # noqa: F811
    left = {}
    runs = review_events._dir()

    def cut():
        (path,) = runs.glob("*.json")
        left[path] = json.loads(path.read_text())

    claude.meanwhile = cut
    claude.replies = [SHIP]
    desk.queued()
    ((path, record),) = left.items()
    if how == "gone":
        done = subprocess.Popen(["true"])
        done.wait()
        record["pid"] = done.pid
    else:
        record["born"] = "1"
    path.write_text(json.dumps(record))
    restart()
    _start, end = events_since(work_feed.EMPTY)
    assert (end["state"], end["verdict"], end["cost_usd"]) == ("interrupted", None, None)
    assert end["round_cap"] == 3
    assert json.loads(path.read_text())["end"] == {k: v for k, v in end.items() if k != "type"}


def test_old_runs_are_dropped_but_not_one_still_going(desk, claude, monkeypatch):  # noqa: F811, ARG001
    monkeypatch.setattr(review_events, "KEEP", 2)
    make = lambda: review_events.Run("loop", "a", "repo", "x", "opus", 1)  # noqa: E731
    first = make()
    with first.going(False):
        for n in range(4):
            run = make()
            with run.going(False):
                pass
            run.finish(0.1, "CLEAN", 0, 0)
            path = review_events._dir() / f"{run.run_id}.json"
            os.utime(path, (1000 + n, 1000 + n))
        assert first.run_id in review_events.runs()
        assert len(review_events.runs()) <= 4


def test_nothing_that_goes_wrong_here_stops_a_review(desk, claude, monkeypatch):  # noqa: F811
    monkeypatch.setattr(review_events, "_dir", lambda: desk.repo / "first" / "not-a-folder")
    claude.replies = [SHIP]
    desk.queued()
    assert review_loop.get("a").reason.startswith("reviewer says ship")
    assert review_events.runs() == {}


def boom(*_a, **_kw):
    raise RuntimeError("a bug in the event code")


BUGS = ["_change_totals", "_write", "_born", "_prune", "count_labels"]


@pytest.mark.parametrize("bug", BUGS)
def test_a_bug_here_changes_nothing_of_a_loop(desk, claude, monkeypatch, bug):  # noqa: F811
    monkeypatch.setattr(review_events, bug, boom)
    claude.replies = [FIX, SHIP]
    desk.queued()
    assert review_loop.get("a").reason.startswith("reviewer says ship after 2 rounds")
    assert (desk.change.rounds, desk.change.cost) == (2, 0.8)


# -- the review that gates a ship --

GOOD = "All fine.\n\n1. `app.py:3` — NIT. A typo.\n\nSHIP"
BAD = "**MUST FIX**\n\n1. `app.py:3`: crashes\n2. `app.py:9`: loses data\n\n**NIT**\n\n3. typo\n\nDO NOT SHIP"


@pytest.fixture
def final(desk, claude, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ship_review, "REPO", desk.wt)
    monkeypatch.setenv("LUMBERGH_SHIP_REVIEWS", str(tmp_path / "receipts"))
    monkeypatch.setenv("LUMBERGH_SESSION", "builder")
    commit(desk.wt, "work")
    return claude


@pytest.mark.parametrize("target", ["x", "HEAD"])
@pytest.mark.parametrize(
    ("text", "verdict", "must_fix", "nits"), [(GOOD, "SHIP", 0, 1), (BAD, "HOLD", 2, 1)]
)
def test_a_final_review_tells_its_start_and_end(final, target, text, verdict, must_fix, nits):
    final.replies = [text]
    assert ship_review.review("main", target)[0] == verdict
    start, end = events_since(work_feed.EMPTY)
    assert start == {
        "type": "review_run", "run_id": end["run_id"], "session": "builder", "repo": "repo",
        "branch": "x", "reviewer": "final", "model": "opus", "round": None, "resumed": False,
    }  # fmt: skip
    del end["duration_s"]
    assert end == {
        "type": "review_run_end", "run_id": start["run_id"], "state": "done",
        "verdict": verdict, "must_fix": must_fix, "nits": nits, "cost_usd": 0.4,
        "tokens_in": TOLD["input"], "tokens_out": TOLD["output"],
        "change_cost_usd": 0.4, "change_rounds": 0, "round_cap": None,
    }  # fmt: skip


def test_a_final_review_shows_what_the_changes_loops_used(desk, final):  # noqa: F811
    final.replies = [SHIP, GOOD]
    desk.queued()
    ship_review.review("main", "x")
    end = events_since(work_feed.EMPTY)[-1]
    # the whole change's cost: the loop's round and this final review
    assert (end["verdict"], end["change_cost_usd"], end["change_rounds"]) == ("SHIP", 0.8, 1)


@pytest.mark.parametrize(
    ("reply", "state", "cost"),
    [(subprocess.TimeoutExpired("claude", 1), "timeout", None), (BROKE, "failed", 1.2)],
)
def test_a_final_review_that_cant_run_is_told_so(final, reply, state, cost):
    final.replies = [reply]
    assert ship_review.review("main", "x")[0] == "HOLD"
    _start, end = events_since(work_feed.EMPTY)
    assert (end["state"], end["cost_usd"], end["verdict"]) == (state, cost, None)


@pytest.mark.parametrize("bug", [*BUGS, "Run"])
def test_a_bug_here_changes_no_verdict_cost_or_receipt(final, monkeypatch, bug):
    monkeypatch.setattr(review_events, bug, boom)
    final.replies = [GOOD]
    verdict, _text, cost = ship_review.review("main", "x")
    assert (verdict, cost) == ("SHIP", 0.4)
    assert ship_review.receipt(ship_review.tree_of("x")) == "SHIP"


@pytest.mark.usefixtures("final")
def test_no_reviewer_no_event():
    assert ship_review.review("x", "x")[0] == "HOLD"  # no change to review
    assert events_since(work_feed.EMPTY) == []


@pytest.mark.parametrize(
    ("text", "counts"),
    [
        ("I found no MUST FIX problem.\n\nSHIP", (0, 0)),
        ("**MUST FIX: a**\n- **Where:** f.py:1\n\n**NIT: b**\n\n**NIT: c**\nDO NOT SHIP", (1, 2)),
        ("**1. MUST FIX: `f.py:1`**\n\nSituation:\n- x\n\n**2. NIT: `g.py:2`**", (1, 1)),
        ("## NITs\n\n- a\n  - more of a\n- b\n\n**Checked**\n- c\n\nSHIP", (0, 2)),
    ],
)
def test_counting_a_final_reviewers_findings(text, counts):
    assert review_events.count_labels(text) == counts


def test_neither_reviewer_can_use_subagents(desk, final, monkeypatch):  # noqa: F811
    """Round 1, a resumed round 2 and the ship's reviewer, as they are really started."""
    cmds = []
    run = review.subprocess.run

    def seen(cmd, **kw):
        if cmd[0] == "claude":
            cmds.append(cmd)
        return run(cmd, **kw)

    monkeypatch.setattr(review.subprocess, "run", seen)
    final.replies = [FIX, SHIP, GOOD]
    desk.queued()
    ship_review.review("main", "x")
    assert len(cmds) == 3
    assert "--resume" in cmds[1]
    for cmd in cmds:
        assert {"Task", "Agent"} <= set(cmd[cmd.index("--disallowedTools") + 1].split(","))
        assert not {"Task", "Agent"} & set(cmd[cmd.index("--tools") + 1].split(","))


# -- the hand-back and the answers --


def test_the_hand_back_is_a_send_from_the_run_with_no_body(desk, claude, monkeypatch):  # noqa: F811
    claude.replies = [FIX]
    desk.settings["rounds"] = 1
    desk.queued()
    (run_id,) = review_events.runs()
    monkeypatch.setattr(review_router, "_hand_back", lambda *_a, **_kw: {})
    review_router._loop_hand_back("a", "a", "Mode: loop, round 1: fix secret_plan.py")
    sends = {s["id"]: {**s, "label": "other", "text": ""} for s in comms.recent()}
    (e,) = work_feed.diff(work_feed.EMPTY, {**work_feed.EMPTY, "sends": sends}, 5.0)
    assert (e["type"], e["from"], e["to"], e["text"]) == ("send", f"rev:{run_id}", "a", "")
    assert "secret_plan" not in json.dumps(e)


def test_a_hand_back_that_was_refused_is_no_send(desk, claude, monkeypatch):  # noqa: F811
    claude.replies = [FIX]
    desk.settings["rounds"] = 1
    desk.queued()

    def busy(*_a, **_kw):
        raise review_router._NotIdle("a", review_router.SessionState.WORKING)

    monkeypatch.setattr(review_router, "_hand_back", busy)
    with contextlib.suppress(review_loop.NotIdleError):
        review_router._loop_hand_back("a", "a", "x")
    assert comms.recent() == []


@pytest.mark.parametrize("what", ["go", "stop", "pivot"])
def test_billys_answer_is_told_without_his_words(desk, what):  # noqa: F811
    desk.script(("fix first", 0.1))
    desk.queued()
    before = picture()
    now = time.time()
    review_answer.answer("a", what, "his own words", "Billy", "card")
    (e,) = events_since(before)
    assert now - 1 <= e.pop("at") <= time.time() + 1
    assert e == {"type": "review_answer", "session": "a", "branch": "x", "answer": what}


def test_an_answer_that_was_refused_is_not_told(desk):  # noqa: F811
    desk.script(("ship", 0.1))
    desk.queued()
    with pytest.raises(review_answer.AnswerError):
        review_answer.answer("a", "go", None, "Billy", "card")
    assert events_since(work_feed.EMPTY) == []


def test_starting_a_loop_by_hand_over_one_that_waits_is_a_go(desk, claude, monkeypatch):  # noqa: F811
    monkeypatch.setattr(review_router, "get_session_workdir", lambda _n: desk.wt)
    claude.replies = [FIX, SHIP]
    desk.settings["rounds"] = 1
    desk.queued()
    before = picture()
    review_router.start_loop("a", review_router.LoopBody(run_checks=False))
    told = [e for e in events_since(before) if e["type"] == "review_answer"]
    assert [(e["session"], e["branch"], e["answer"]) for e in told] == [("a", "x", "go")]


def test_a_scrubbed_final_run_of_no_session_keeps_an_invented_branch():
    run = {"v": 1, "t": 2, "type": "review_run", "run_id": "r", "session": None, "repo": "acme",
           "branch": "acme/login", "reviewer": "final"}  # fmt: skip
    ((out,), _names) = work_scrub.scrub([run])
    assert out["session"] is None
    assert out["branch"]
    assert "acme" not in json.dumps(out)


def test_a_scrubbed_recording_keeps_the_runs_but_no_name():
    run = {"run_id": "abc123", "session": "acme-login", "repo": "acme", "branch": "acme/login",
           "reviewer": "loop", "model": "opus", "round": 1, "resumed": False}  # fmt: skip
    end = {"v": 1, "t": 3, "type": "review_run_end", "run_id": "abc123", "state": "done", "nits": 2}
    events = [
        {"v": 1, "t": 1, "type": "snapshot", "sessions": [], "items": [], "sends": [],
         "review_runs": [run]},
        {"v": 1, "t": 2, "type": "review_run", **run},
        end,
        {"v": 1, "t": 4, "type": "send", "id": "s1", "from": "rev:abc123", "to": "acme-login",
         "at": 4, "label": "other", "text": ""},
        {"v": 1, "t": 5, "type": "review_answer", "session": "acme-login", "branch": "acme/login",
         "answer": "go", "at": 5},
    ]  # fmt: skip
    out, _names = work_scrub.scrub(events)
    assert "acme" not in json.dumps(out)
    assert out[2] == end
    assert out[3]["from"] == "rev:abc123"
    shown = out[3]["to"]
    assert {out[0]["review_runs"][0]["session"], out[1]["session"], out[4]["branch"]} == {shown}
    assert out[1]["model"] == "opus"
    assert {"acme", "acme-login", "acme/login"} <= work_scrub.originals(events)
    assert "rev:abc123" not in work_scrub.originals(events)
