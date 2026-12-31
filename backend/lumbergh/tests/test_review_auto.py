"""`lb stage <s> queued` and the line of sessions waiting for a review loop."""

import json
import subprocess
import time

import pytest

from lumbergh import review, review_auto, review_loop, review_pr, review_repos
from lumbergh.idle_monitor import idle_monitor
from lumbergh.routers import sessions

ON = {"loop": True, "reviewer": "claude", "rounds": 2, "checks": False, "finish": "direct"}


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
def test_queued_by_the_turn_a_limit_cut_into_needs_a_new_prompt(desk, monkeypatch, reason):
    """neon r1: Stop doesn't end the session's turn. It went on, said queued as CLAUDE.md
    asks, and got a new loop with a new budget seconds after Billy's Stop."""
    say("a")
    review_auto.tick()
    ((loop, _, _),) = desk.started
    loop.state, loop.reason = "done", reason
    loop.finished_at = review_loop.datetime.now(tz=review_loop.UTC).isoformat()
    assert say("a").startswith("no new review loop")
    assert review_auto.waiting() == []
    monkeypatch.setattr(review_auto.said_stage, "prompt_at", lambda _n: time.time())
    assert say("a").startswith("review loop queued")
    assert review_auto.tick() == "a"


@pytest.mark.usefixtures("desk")
def test_a_reply_before_anyone_looked_at_the_cut_loop_still_counts():
    """ship review of bundle/loop: the loop was stamped as ended by the first look at it,
    which was the `queued` itself, so Billy's go-ahead before it was refused."""
    review_loop._save(review_loop.Loop("a", "/w", "a", 3, 2.0, round=2))
    review_loop.reset()
    review_auto.resume()  # the server starts; no board or review page is open
    time.sleep(0.01)
    review_auto.said_stage.note_hook("a", "UserPromptSubmit")
    time.sleep(0.01)
    assert say("a").startswith("review loop queued")
    assert review_auto.tick() == "a"


def _shipped_loop(desk, monkeypatch, now_work):
    say("a")
    review_auto.tick()
    ((loop, _, _),) = desk.started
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
    assert len(set(seen)) == 4
    assert review.work_id(str(repo.parent / "nowhere")) is None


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
