"""`lb stage <s> queued` and the line of sessions waiting for a review loop."""

import json
import subprocess
import time

import pytest

from lumbergh import review, review_auto, review_change, review_loop, review_pr, review_repos
from lumbergh.idle_monitor import idle_monitor
from lumbergh.routers import sessions

ON = {**review_repos.DEFAULTS, "loop": True, "rounds": 2, "checks": False}


class Desk:
    """The world around the line: which sessions exist, what is running, what started."""

    def __init__(self):
        self.sessions = {"a", "b", "c"}
        self.live = {"a", "b", "c"}
        self.settings = dict(ON)
        self.usable = True
        self.busy = False
        self.changed = True
        self.started: list = []  # (loop, ports, scope)

    def names(self):
        return [loop.session for loop, _, _ in self.started]

    def finish(self):
        for loop, _, _ in self.started:
            loop.state = "done"


@pytest.fixture
def desk(tmp_path, monkeypatch):
    d = Desk()
    monkeypatch.setattr(review_auto, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(review_loop, "_dir", lambda: tmp_path / "loops")
    monkeypatch.setattr(review_auto, "_start_worker", lambda: None)  # the tests call tick()
    monkeypatch.setattr(sessions, "get_stored_sessions", lambda: {n: {} for n in d.sessions})
    monkeypatch.setattr(sessions, "get_live_sessions", lambda: dict.fromkeys(d.live))
    monkeypatch.setattr(sessions, "get_session_workdir", lambda n: tmp_path / n)
    monkeypatch.setattr(idle_monitor, "live_targets", lambda: d.live)
    monkeypatch.setattr(review_repos, "repo_of", lambda w: w)
    monkeypatch.setattr(review_repos, "of", lambda _r: (d.settings, d.usable))
    monkeypatch.setattr(review_pr, "find", lambda _w: None)
    # One change per session here, whatever a test's fake git says (test_review_change).
    monkeypatch.setattr(review_change, "is_of", lambda *_a: True)
    monkeypatch.setattr(review, "busy", lambda: d.busy)
    monkeypatch.setattr(review_auto, "whole_change", lambda _w: review.Scope("since", commit="x"))
    monkeypatch.setattr(review, "anything_to_review", lambda *_a: d.changed)

    def start(loop, ports, scope):
        review_loop._loops[loop.key] = loop
        d.started.append((loop, ports, scope))

    monkeypatch.setattr(review_loop, "start", start)
    review_auto.reset()
    review_loop.reset()
    yield d
    review_auto.reset()
    review_loop.reset()


def say(name, stage="queued"):
    return review_auto.on_stage(name, stage, time.time())


def test_queued_starts_a_loop_with_the_repos_settings(desk):
    assert say("a") == "review loop queued, 0 ahead of it"
    assert review_auto.tick() == "a"
    ((loop, ports, _scope),) = desk.started
    assert (loop.session, loop.max_rounds, loop.cost_limit) == ("a", 2, 2.0)
    assert (ports._reviewer, ports._run_checks) == ("claude", False)
    assert review_auto.waiting() == []


def test_a_queued_loop_costs_no_more_than_the_dialogs_default(desk):
    """Nobody watches it start, so it never gets more than a loop started by hand would."""
    from lumbergh.routers.review import LoopBody

    say("a")
    review_auto.tick()
    assert desk.started[0][0].cost_limit == LoopBody().cost_limit == 2.0


def test_with_loop_off_queued_is_only_a_said_stage(desk):
    desk.settings["loop"] = False
    assert say("a") is None
    assert review_auto.waiting() == []


def test_the_others_wait_their_turn_in_the_order_they_came(desk):
    for name in ("b", "a", "c"):
        say(name)
    say("b")  # saying it again keeps its place
    assert review_auto.tick() == "b"
    assert review_auto.tick() is None  # b's loop runs, between its rounds too
    assert review_auto.waiting() == ["a", "c"]
    desk.finish()
    desk.busy = True  # a review started by hand
    assert review_auto.tick() is None
    desk.busy = False
    assert review_auto.tick() == "a"
    desk.finish()
    assert review_auto.tick() == "c"


@pytest.mark.usefixtures("desk")
def test_the_line_survives_a_restart():
    say("a")
    say("b")
    review_auto._line.clear()  # the process is gone; the file is not
    review_auto.resume()
    assert review_auto.waiting() == ["a", "b"]


def test_a_stopped_session_keeps_its_place_and_a_deleted_one_leaves(desk):
    for name in ("a", "b", "c"):
        say(name)
    desk.live = {"c"}
    desk.sessions = {"a", "c"}
    assert review_auto.tick() == "c"
    assert review_auto.waiting() == ["a"]


def test_saying_another_stage_leaves_the_line(desk):
    say("a")
    say("a", "building")
    assert review_auto.tick() is None
    assert not desk.started


@pytest.mark.usefixtures("desk")
def _asked_again_during_the_loop(desk, reason, monkeypatch, work="new", seen="old", stop=False):
    """a's loop reviewed work ``seen`` and ended with ``reason``; a said queued again in it."""
    say("a")
    review_auto.tick()
    assert "after it" in say("a")
    assert review_auto.tick() is None  # it waits for its own loop to end
    assert review_auto.waiting() == ["a"]
    monkeypatch.setattr(review, "work_id", lambda _w: work)
    ((loop, _, _),) = desk.started
    loop.base = "b"
    monkeypatch.setattr(review, "_git_ok", lambda *_a: True)
    monkeypatch.setattr(review, "_git", lambda *_a, **_kw: "h t")
    loop.rounds = [{"round": 1, "findings": [], "work": seen, "head": "h"}]
    loop.stop_requested = stop
    loop.state, loop.reason = "done", reason
    loop.finished_at = review_loop.datetime.now(tz=review_loop.UTC).isoformat()
    return review_auto.tick()


SHIP = "reviewer says ship after 1 round"


def test_work_done_during_a_loop_that_shipped_without_it_gets_its_own_loop(desk, monkeypatch):
    assert _asked_again_during_the_loop(desk, SHIP, monkeypatch) == "a"
    assert desk.names() == ["a", "a"]


def test_stop_during_a_ships_hand_back_starts_no_new_loop(desk, monkeypatch):
    """Stop keeps the "reviewer says ship" reason, so the reason alone looked like a clean
    ship and a new paid loop started seconds after Billy pressed Stop."""
    reason = f"{SHIP}; 1 finding left, not handed back: stopped by you"
    assert _asked_again_during_the_loop(desk, reason, monkeypatch, stop=True) is None
    assert review_auto.waiting() == []


def test_work_that_cannot_be_compared_counts_as_moved(desk, monkeypatch):
    assert _asked_again_during_the_loop(desk, SHIP, monkeypatch, work=None, seen=None) == "a"


def test_the_same_work_is_not_reviewed_twice(desk, monkeypatch):
    assert _asked_again_during_the_loop(desk, SHIP, monkeypatch, work="old") is None
    assert review_auto.waiting() == []


@pytest.mark.parametrize("reason", ["cost limit: $20 used of $20", "stopped by you"])
def test_a_limit_or_a_stop_is_never_gone_around_by_a_new_loop(desk, monkeypatch, reason):
    assert _asked_again_during_the_loop(desk, reason, monkeypatch) is None
    assert review_auto.waiting() == []


@pytest.mark.parametrize("reason", ["cost limit: $2 used of $2", "stopped by you"])
def test_queued_by_the_turn_a_limit_cut_into_needs_a_recorded_answer(desk, monkeypatch, reason):
    """neon r1: Stop doesn't end the session's turn. It went on, said queued as CLAUDE.md
    asks, and got a new loop with a new budget seconds after Billy's Stop."""
    say("a")
    review_auto.tick()
    ((loop, _, _),) = desk.started
    loop.state, loop.reason = "done", reason
    loop.finished_at = review_loop.datetime.now(tz=review_loop.UTC).isoformat()
    assert say("a").startswith("no new review loop")
    assert review_auto.waiting() == []
    review_auto.said_stage.note_hook("a", "UserPromptSubmit")  # typing is no answer
    monkeypatch.setattr(idle_monitor, "last_input_at", lambda _n: time.time())
    assert say("a").startswith("no new review loop")
    review_loop.record_answer(loop, {"answer": "stop"})
    assert say("a") == "no new review loop: Billy stopped it; it needs his go or pivot first"
    review_loop.record_answer(loop, {"answer": "pivot"})
    assert say("a").startswith("review loop queued")
    assert review_auto.tick() == "a"


@pytest.mark.usefixtures("desk")
def test_a_loop_from_before_answers_were_recorded_does_not_ask_again():
    """It was answered the old way, by a prompt after its end. One that was not still asks,
    and a prompt from now on is no answer."""
    old = review_loop.Loop("a", "/w", "a", 3, 2.0, round=2, state="done", reason="cost limit")
    old.finished_at = review_loop.datetime.now(tz=review_loop.UTC).isoformat()

    def saved_by_the_old_server():
        data = review_loop.as_dict(old)
        for new in ("answer", "answers"):
            del data[new]
        review_loop._dir().mkdir(parents=True, exist_ok=True)
        (review_loop._dir() / "a.json").write_text(json.dumps(data))
        review_loop.reset()

    saved_by_the_old_server()
    assert review_loop.waits_for_billy(review_loop.get("a"))
    time.sleep(0.01)
    review_auto.said_stage.note_hook("a", "UserPromptSubmit")
    review_loop.reset()
    assert review_loop.waits_for_billy(review_loop.get("a"))
    saved_by_the_old_server()
    assert not review_loop.waits_for_billy(review_loop.get("a"))
    time.sleep(0.01)
    assert say("a").startswith("review loop queued")


def _shipped_loop(desk, monkeypatch, now_work):
    say("a")
    review_auto.tick()
    ((loop, _, _),) = desk.started
    loop.base = "b"
    monkeypatch.setattr(review, "_git_ok", lambda *_a: True)
    monkeypatch.setattr(review, "_git", lambda *_a, **_kw: "h t")
    loop.rounds = [{"round": 1, "findings": [], "work": "seen", "head": "h"}]
    loop.state, loop.reason = "done", SHIP
    loop.finished_at = review_loop.datetime.now(tz=review_loop.UTC).isoformat()
    monkeypatch.setattr(review, "work_id", lambda _w: now_work)
    time.sleep(0.01)


def test_queued_after_a_clean_ship_of_the_same_work_starts_no_loop(desk, monkeypatch):
    """Billy asks a question, the turn ends with queued: that paid for the same review again."""
    _shipped_loop(desk, monkeypatch, "seen")
    assert say("a") == "no new review loop: its loop reviewed exactly this work"
    assert review_auto.tick() is None
    assert desk.names() == ["a"]


def test_queued_after_a_clean_ship_with_new_work_starts_one(desk, monkeypatch):
    _shipped_loop(desk, monkeypatch, "moved on")
    assert say("a").startswith("review loop queued")
    assert review_auto.tick() == "a"


def test_queued_with_nothing_changed_is_an_answer_not_a_failed_loop(desk):
    desk.changed = False
    assert say("a") == "no new review loop: nothing to review: no changes"
    assert review_auto.tick() is None
    assert review_loop.get("a") is None  # no failure on its card, nothing to ask Billy
    desk.changed = True
    assert say("a").startswith("review loop queued")  # and no new prompt is needed
    desk.changed = False  # undone while it waited
    assert review_auto.tick() is None
    assert (review_auto.waiting(), review_loop.get("a")) == ([], None)


def test_anything_to_review(tree):
    repo, _wt = tree
    base = _git(repo, "rev-parse", "HEAD")
    assert not review.anything_to_review(str(repo), base)
    (repo / "uv.lock").write_text("x")
    assert not review.anything_to_review(str(repo), base)
    (repo / "new").write_text("x")
    assert review.anything_to_review(str(repo), base)
    _commit(repo, "done")
    assert review.anything_to_review(str(repo), base)


@pytest.mark.parametrize("why", ["nothing changed", "limit"])
def test_a_refused_queued_is_no_longer_the_cards_stage(desk, why):
    from lumbergh import said_stage, work_state

    if why == "limit":
        say("a")
        review_auto.tick()
        review_loop.fail(desk.started[0][0], "cost limit: $2 used of $2")
        time.sleep(0.01)
    desk.changed = why == "limit"
    said_stage.say("a", "queued", needs_you="which name?")
    record = said_stage.get("a")
    assert review_auto.on_stage("a", "queued", record["at"]).startswith("no new review loop")
    said = said_stage.get("a")
    now = time.time()
    card = work_state.derive({"name": "a", "said": said, "in_line": False}, now)
    assert card["stage"] == "building"
    assert card["needs_you"]["why"] == "which name?"  # what it asked is still asked
    said_stage.say("a", "queued")
    record = said_stage.get("a")
    assert work_state.derive({"name": "a", "said": record}, now)["stage"] == "queued"
    # Said again on a place an earlier request holds: when that is refused, so is this.
    said_stage.refuse_queued("a", record["at"] - 1)
    f = {"name": "a", "said": said_stage.get("a")}
    assert work_state.derive(f, now)["stage"] == "building"
    assert work_state.derive({**f, "in_line": True}, now)["stage"] == "queued"


def test_a_loop_started_by_hand_while_this_one_was_made_ready_goes_first(desk, monkeypatch):
    def slow(_workdir):
        desk.busy = True
        return review.Scope("since", commit="x")

    monkeypatch.setattr(review_auto, "whole_change", slow)
    say("a")
    assert review_auto.tick() is None
    assert not desk.started
    assert review_auto.waiting() == ["a"]


def test_work_id_moves_with_commits_edits_and_new_files(tree):
    repo, _wt = tree
    seen = [review.work_id(str(repo))]
    (repo / "first").write_text("edited")
    seen.append(review.work_id(str(repo)))
    (repo / "new").write_text("x")
    seen.append(review.work_id(str(repo)))
    assert review.work_id(str(repo)) == seen[-1]
    _commit(repo, "second")
    seen.append(review.work_id(str(repo)))
    # Committing "new" and the edit is the same content; "second" is not.
    assert len(set(seen)) == 4
    _git(repo, "commit", "-q", "--allow-empty", "-m", "empty")
    assert review.work_id(str(repo)) == seen[-1]
    assert review.work_id(str(repo.parent / "nowhere")) is None


def test_committing_the_reviewed_work_is_the_same_work_and_leaves_the_repo_alone(tree):
    """ship review: a loop shipped uncommitted work, the session committed exactly that and
    said queued, and it was reviewed and paid for again."""
    repo, wt = tree
    _git(repo, "worktree", "add", "-q", "-b", "x", str(wt))
    (wt / "first").write_text("edited")
    (wt / "dir").mkdir()
    (wt / "dir" / "new").write_text("x")
    before = (_git(wt, "status", "--porcelain"), _git(wt, "count-objects", "-v"))
    reviewed = review.work_id(str(wt))
    assert review.work_id(str(wt / "dir")) == reviewed  # wherever in the tree it is asked
    assert (_git(wt, "status", "--porcelain"), _git(wt, "count-objects", "-v")) == before
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", "exactly that")
    assert review.work_id(str(wt)) == reviewed == _git(wt, "rev-parse", "HEAD^{tree}")
    (wt / "first").write_text("edited again")
    assert review.work_id(str(wt)) != reviewed


@pytest.fixture
def shipped_wip(desk, tree, monkeypatch):
    """a's loop shipped its worktree's one commit and uncommitted work, all of it."""
    repo, wt = tree
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "worktree", "add", "-q", "-b", "x", str(wt))
    _commit(wt, "one")
    for name in ("two", "three"):
        (wt / name).write_text(name)
    monkeypatch.setattr(review_auto, "whole_change", lambda _w: review.Scope("since", commit=base))
    say("a")
    review_auto.tick()
    ((loop, _, _),) = desk.started
    loop.workdir, loop.base = str(wt), base
    head = _git(wt, "rev-parse", "HEAD")
    loop.rounds = [{"round": 1, "findings": [], "work": review.work_id(str(wt)), "head": head}]
    loop.state, loop.reason = "done", SHIP
    loop.finished_at = review_loop.datetime.now(tz=review_loop.UTC).isoformat()
    time.sleep(0.01)
    return wt, loop


def _card(wt, loop):
    from lumbergh import said_stage, work_state

    at = said_stage.say("a", "queued")["at"]
    answer = review_auto.on_stage("a", "queued", at)
    facts = {
        "name": "a",
        "said": said_stage.get("a"),
        "in_line": "a" in review_auto.waiting(),
        "head": _git(wt, "rev-parse", "HEAD"),
        "loop": {"state": "done", "reason": SHIP, "head": loop.rounds[-1]["head"],
                 "finished_at": time.time() - 1},
    }  # fmt: skip
    return answer, work_state.derive(facts, time.time())["stage"]


SAME = "no new review loop: its loop reviewed exactly this work"


def test_queued_after_committing_shipped_work_starts_none_and_the_card_is_ready(shipped_wip):
    wt, loop = shipped_wip
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", "exactly that")
    assert _card(wt, loop) == (SAME, "ready")


def test_a_commit_of_only_a_part_does_not_take_the_verdict(shipped_wip):
    """neon r1: the rest was still in the folder, so it matched, and a commit without it
    was marked as the one the reviewer shipped."""
    wt, loop = shipped_wip
    _git(wt, "add", "two")
    _git(wt, "commit", "-qm", "a part")
    assert _card(wt, loop) == (SAME, "building")


def test_a_loop_on_a_later_start_does_not_stand_for_the_whole_change(shipped_wip):
    wt, loop = shipped_wip
    loop.base = _git(wt, "rev-parse", "HEAD")  # by hand, on the last changes only
    answer, stage = _card(wt, loop)
    assert answer.startswith("review loop queued")
    assert stage == "queued"


@pytest.mark.parametrize(
    ("scope", "whole"),
    [
        (None, True),
        (review.Scope("last_n", n=1), True),
        (review.Scope("last_n", n=1, uncommitted=False), False),
        (review.Scope("last_n", n=1, paths=["first"]), False),
    ],
)
def test_only_a_review_of_the_whole_folder_marks_its_work(tree, monkeypatch, scope, whole):
    """neon r1: a loop on chosen paths or commits only shipped, and `queued` on the rest was
    refused as reviewed."""

    def stop_here(*_a, **_kw):
        raise review.ReviewError("far enough")

    asked = []
    monkeypatch.setattr(review, "work_id", lambda w: asked.append(w))
    monkeypatch.setattr(review, "build_bundle", stop_here)
    with pytest.raises(review.ReviewError, match="far enough"):
        review.start("s", str(tree[0]), None, None, "claude", scope)
    assert bool(asked) is whole


def test_a_waiting_session_has_its_folder_read_once_not_at_every_look(desk, monkeypatch):
    _shipped_loop(desk, monkeypatch, "moved on")
    say("a")
    reads = []
    monkeypatch.setattr(review, "work_id", lambda _w: reads.append(1) or "moved on")
    desk.busy = True
    for _ in range(4):
        review_auto.tick()
    assert len(reads) == 1
    desk.busy = False
    monkeypatch.setattr(review, "work_id", lambda _w: "seen")  # put back while it waited
    assert review_auto.tick() is None
    assert review_auto.waiting() == []


def test_work_too_big_or_odd_for_a_tree_still_has_a_mark(tree, monkeypatch):
    repo, _wt = tree
    subprocess.run(["git", "init", "-q", str(repo / "nested")], check=True)  # no commit in it
    odd = review.work_id(str(repo))
    assert odd.startswith("stat:")
    assert review.work_id(str(repo)) == odd
    (repo / "nested").rename(repo.parent / "away")
    monkeypatch.setattr(review, "WORK_MAX", 10)
    (repo / "big").write_text("x" * 11)
    big = review.work_id(str(repo))
    assert big.startswith("stat:")
    (repo / "big").write_text("x" * 12)
    assert review.work_id(str(repo)) != big


def test_reading_the_work_leaves_a_split_index_and_the_hooks_alone(tree):
    repo, _wt = tree
    _git(repo, "config", "core.splitIndex", "true")
    _commit(repo, "second")
    hook = repo / ".git" / "hooks" / "post-index-change"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch {repo.parent}/ran\n")
    hook.chmod(0o755)
    (repo / "new").write_text("x")

    def files():
        return sorted(p.name for p in (repo / ".git").iterdir())

    before = files()
    assert not review.work_id(str(repo)).startswith("stat:")
    assert files() == before
    assert not (repo.parent / "ran").exists()


@pytest.mark.parametrize("reason", ["stopped by you", "cost limit: $2 used of $2"])
@pytest.mark.parametrize("when", ["after the line was checked", "while made ready"])
def test_a_loop_that_ends_between_the_checks_is_not_gone_around(desk, monkeypatch, reason, when):
    """ship review: A's loop ended just after _settle saw it running, and A, queued again
    during it, got a new loop and a new budget despite the Stop."""
    say("a")
    review_auto.tick()
    ((loop, _, _),) = desk.started
    time.sleep(0.01)
    say("a")

    def end():
        loop.reason, loop.state = reason, "done"
        loop.finished_at = review_loop.datetime.now(tz=review_loop.UTC).isoformat()

    if when == "while made ready":  # a loop started and ended by hand in that moment
        review_loop._loops.pop("a")

        def slow(_w):
            review_loop._loops["a"] = loop
            end()
            return review.Scope("since", commit="x")

        monkeypatch.setattr(review_auto, "whole_change", slow)
    else:
        settle = review_auto._settle
        monkeypatch.setattr(review_auto, "_settle", lambda: (settle(), end()))
    assert review_auto.tick() is None
    monkeypatch.undo()
    assert len(desk.started) == 1


def test_a_loop_seen_as_ended_always_has_its_time(monkeypatch):
    seen = []

    class Watched(review_loop.Loop):
        def __setattr__(self, key, value):
            if key == "state" and value == "done":
                seen.append(self.finished_at)
            super().__setattr__(key, value)

    def broken(*_a):
        raise RuntimeError("x")

    monkeypatch.setattr(review_loop, "_rounds", broken)
    review_loop.drive(Watched("a", "/w", "a", 1, 2.0), None, None)
    assert seen
    assert all(seen)


@pytest.mark.usefixtures("desk")
def test_a_loop_started_by_hand_since_takes_the_place_of_the_queued_one():
    say("a")
    by_hand = review_loop.Loop("a", "/w", "a", 2, 2.0, state="done")
    review_loop._loops["a"] = by_hand
    assert review_auto.tick() is None
    assert review_auto.waiting() == []


def test_a_broken_settings_file_costs_nobody_their_place_but_loop_off_does(desk):
    say("a")
    desk.settings, desk.usable = dict(review_repos.DEFAULTS), False
    assert review_auto.tick() is None
    assert review_auto.waiting() == ["a"]
    desk.usable = True
    assert review_auto.tick() is None
    assert review_auto.waiting() == []


@pytest.mark.usefixtures("desk")
def test_one_that_cannot_start_says_so_and_the_next_one_goes(monkeypatch):
    def broken(workdir):
        if workdir.endswith("a"):
            raise review.ReviewError("git rev-parse failed")
        return review.Scope("since", commit="x")

    monkeypatch.setattr(review_auto, "whole_change", broken)
    say("a")
    say("b")
    assert review_auto.tick() == "b"
    line = review_loop.ask(review_loop.get("a"))
    assert line.startswith("review loop stopped: the loop failed: could not start: git rev-parse")


@pytest.mark.usefixtures("desk")
def test_the_worker_empties_the_line_and_ends(monkeypatch):
    monkeypatch.undo()
    seen = []

    def tick():
        seen.append(1)
        review_auto._line.clear()

    monkeypatch.setattr(review_auto, "tick", tick)
    with review_auto._guard:
        review_auto._line.append({"session": "a", "at": 1.0})
        review_auto._start_worker()
        worker = review_auto._worker
    worker.join(5)
    assert seen
    assert review_auto._worker is None


# -- what is reviewed --


def _git(cwd, *args):
    out = subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True, capture_output=True, text=True,
    )  # fmt: skip
    return out.stdout.strip()


def _commit(cwd, name):
    (cwd / name).write_text(name)
    _git(cwd, "add", "-A")
    _git(cwd, "commit", "-q", "-m", name)
    return _git(cwd, "rev-parse", "HEAD")


@pytest.fixture
def tree(tmp_path):
    repo, wt = tmp_path / "repo", tmp_path / "wt"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    _commit(repo, "first")
    return repo, wt


def test_the_scope_is_everything_since_main_uncommitted_included(tree):
    repo, wt = tree
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "worktree", "add", "-q", "-b", "x", str(wt))
    only_wip = review_auto.whole_change(str(wt))
    assert (only_wip.commit, only_wip.uncommitted) == (base, True)
    _commit(wt, "one")
    _commit(repo, "elsewhere")
    scope = review_auto.whole_change(str(wt))
    assert (scope.kind, scope.commit, scope.uncommitted, scope.paths) == ("since", base, True, [])


def test_uncommitted_work_on_a_fresh_main_leaves_out_what_others_landed(tree):
    repo, wt = tree
    _git(repo, "checkout", "-q", "-b", "old")  # the main checkout sits behind main
    _git(repo, "worktree", "add", "-q", str(wt), "main")
    fresh = _commit(wt, "landed by others")
    _git(wt, "checkout", "-q", "-b", "x")
    (wt / "mine").write_text("wip")
    assert review_auto.whole_change(str(wt)).commit == fresh


def test_on_a_forks_long_lived_trunk_the_scope_is_since_that_trunk(tree, monkeypatch):
    monkeypatch.setattr(review, "BRANCH_MAX_COMMITS", 2)
    repo, wt = tree
    _git(repo, "checkout", "-q", "-b", "fork")
    for n in range(3):
        trunk = _commit(repo, f"fork{n}")
    _git(repo, "worktree", "add", "-q", "-b", "x", str(wt))
    _commit(wt, "one")
    assert review_auto.whole_change(str(wt)).commit == trunk


def test_a_long_branch_off_main_is_still_reviewed_whole(tree, monkeypatch):
    monkeypatch.setattr(review, "BRANCH_MAX_COMMITS", 2)
    repo, wt = tree
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "worktree", "add", "-q", "-b", "x", str(wt))
    for n in range(4):
        _commit(wt, f"c{n}")
    assert review_auto.whole_change(str(wt)).commit == base


def test_a_main_checkout_far_ahead_of_main_is_refused_not_reviewed_whole(tree, monkeypatch):
    monkeypatch.setattr(review, "BRANCH_MAX_COMMITS", 2)
    repo, _wt = tree
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "fork")
    _commit(repo, "one")
    assert review_auto.whole_change(str(repo)).commit == base
    for n in range(3):
        _commit(repo, f"fork{n}")
    with pytest.raises(review.ReviewError, match="4 commits ahead of main"):
        review_auto.whole_change(str(repo))


def test_a_session_deleted_during_a_review_leaves_the_line_at_once(desk):
    say("a")
    desk.busy = True
    desk.sessions, desk.live = {"b"}, {"b"}
    assert review_auto.tick() is None
    assert review_auto.waiting() == []


@pytest.mark.usefixtures("desk")
def test_a_bad_line_file_is_not_fatal():
    review_auto._file().parent.mkdir(parents=True, exist_ok=True)
    review_auto._file().write_text(json.dumps([{"nope": 1}]))
    review_auto.resume()
    assert review_auto.waiting() == []
