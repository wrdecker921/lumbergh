"""Rounds and cost belong to the change (a branch), across every review loop on it."""

import os
import subprocess
import time

import pytest

from lumbergh import (
    review,
    review_answer,
    review_auto,
    review_change,
    review_events,
    review_loop,
    review_pr,
    review_record,
    review_repos,
    work_feed,
)
from lumbergh.idle_monitor import idle_monitor
from lumbergh.routers import sessions
from lumbergh.tests.test_review_loop import FIXED, World


def git(where, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@t"]
    out = subprocess.run(
        ["git", "-C", str(where), *who, *args], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def commit(where, name):
    (where / name).write_text(name)
    git(where, "add", "-A")
    git(where, "commit", "-q", "-m", name)
    return git(where, "rev-parse", "HEAD")


class Desk:
    """A repo (its main checkout is prod) and session ``a`` on branch ``x`` in a worktree.
    ``queued()`` says the stage and runs the loop it starts to its end, in ``world``."""

    def __init__(self, tmp_path):
        self.repo, self.wt = tmp_path / "repo", tmp_path / "wt"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        commit(self.repo, "first")
        git(self.repo, "worktree", "add", "-q", "-b", "x", str(self.wt))
        self.settings = {**review_repos.DEFAULTS, "loop": True, "rounds": 3}
        self.world = World(reviews=[], clean_ship=True)
        self.work = 0

    def script(self, *reviews, answers=()):
        self.world.reviews += reviews
        self.world.answers += answers

    def queued(self, new_work=True):
        if new_work:
            self.work += 1
            commit(self.wt, f"work{self.work}")
        time.sleep(0.002)
        said = review_auto.on_stage("a", "queued", time.time())
        started = review_auto.tick()
        return said, started

    @property
    def change(self):
        return review_change.of(str(self.wt))


@pytest.fixture
def desk(tmp_path, monkeypatch):
    for module in (review_auto, review_change, review_events, review_record, review_repos, review):
        monkeypatch.setattr(module, "CONFIG_DIR", tmp_path / "cfg")
    d = Desk(tmp_path)
    monkeypatch.setattr(review_loop, "_dir", lambda: tmp_path / "loops")
    monkeypatch.setattr(review_auto, "_start_worker", lambda: None)
    monkeypatch.setattr(review_auto, "ports_for", lambda _loop: d.world)
    monkeypatch.setattr(review_loop, "_begin", review_loop.drive)
    monkeypatch.setattr(sessions, "get_stored_sessions", lambda: {"a": {}})
    monkeypatch.setattr(sessions, "get_live_sessions", lambda: {"a": {}})
    monkeypatch.setattr(sessions, "get_session_workdir", lambda _n: d.wt)
    monkeypatch.setattr(idle_monitor, "live_targets", lambda: ["a"])
    monkeypatch.setattr(review_repos, "of", lambda _r: (d.settings, True))
    monkeypatch.setattr(review_pr, "find", lambda _w: None)
    monkeypatch.setattr(review_answer, "_tell", lambda _s, _line: None)
    monkeypatch.setattr(work_feed, "_patch_cache", {})
    for module in (review_auto, review_events, review_loop, review):
        module.reset()
    yield d
    for module in (review_auto, review_events, review_loop, review):
        module.reset()


def restart():
    review_loop.reset()
    review_auto._line.clear()
    review_loop.mark_interrupted()


def test_three_queued_in_a_row_share_one_count_and_one_bill(desk):
    desk.script(("ship", 0.3), ("ship", 0.3), ("ship", 0.3))
    for n in (1, 2, 3):
        assert desk.queued()[1] == "a"
        assert (desk.change.rounds, desk.change.cost) == (n, pytest.approx(0.3 * n))
        assert review_loop.rounds_used(review_loop.get("a")) == n
    assert desk.queued()[1] is None  # the fourth is not paid for: it asks
    assert len(desk.world.started) == 3
    loop = review_loop.get("a")
    assert review_loop.waits_for_billy(loop)
    asks = review_loop.ask(loop)
    assert "round 3 of 3" in asks
    assert "reached 3 rounds on this change" in asks
    assert "the latest work is not reviewed" in asks
    assert review_loop.diff_link(loop).endswith(git(desk.wt, "rev-parse", "HEAD"))
    assert "needs Billy's answer" in desk.queued()[0]


def test_a_restart_keeps_the_count(desk):
    desk.script(("ship", 0.9), ("ship", 0.9))
    desk.queued()
    restart()
    desk.queued()
    restart()
    assert (desk.change.rounds, desk.change.cost) == (2, pytest.approx(1.8))
    assert desk.queued()[1] is None  # a third would pass $2
    assert "cost limit: $1.80 used of $2.00 on this change" in review_loop.ask(review_loop.get("a"))
    restart()
    assert review_loop.waits_for_billy(review_loop.get("a"))


def test_rounds_inside_a_loop_count_too_and_it_stops_at_the_changes_limit(desk):
    desk.script(("ship", 0.1), ("fix first", 0.1), ("fix first", 0.1), answers=[(FIXED, True)])
    desk.queued()
    desk.queued()
    loop = review_loop.get("a")
    assert [r["round"] for r in loop.rounds] == [2, 3]
    assert loop.reason.startswith("reached 3 rounds")
    assert "round 2 of 3" in desk.world.handed[0]


def test_go_allows_another_set_of_rounds_on_the_same_totals(desk):
    desk.settings["rounds"] = 1
    desk.script(("fix first", 0.2), ("ship", 0.2), answers=[(FIXED, True)])
    desk.queued()
    review_answer.answer("a", "go", None, "Billy", "card")
    assert review_auto.tick() == "a"
    assert (desk.change.rounds, desk.change.rounds_ok) == (2, 2)
    assert desk.change.cost == pytest.approx(0.4)
    assert desk.queued()[1] is None  # used up again: he is asked again


def test_out_of_money_a_go_must_raise_the_cap_and_can_only_once(desk):
    desk.script(("ship", 1.5), ("ship", 1.5), ("ship", 1.5))
    desk.queued()
    desk.queued()
    go = lambda cap=None: review_answer.answer("a", "go", None, "Billy", "PC", cap)  # noqa: E731
    with pytest.raises(review_answer.AnswerError, match=r"needs a new cap, at least \$3.0"):
        go()
    for bad in (1.0, 2.5, 21, float("nan")):
        with pytest.raises(review_answer.AnswerError, match="the new cap must be"):
            go(bad)
    assert review_loop.waits_for_billy(review_loop.get("a"))
    assert go(3.5)["cap"] == 3.5
    assert desk.change.answers[-1]["cap"] == 3.5
    assert review_auto.tick() == "a"
    assert (desk.change.cost, desk.change.cap) == (pytest.approx(3.0), 3.5)
    desk.queued()
    with pytest.raises(review_answer.AnswerError, match="raised once already"):
        go(10)


def test_a_cap_goes_only_with_a_go(desk):
    desk.script(("ship", 1.5))
    desk.queued()
    desk.queued()
    with pytest.raises(review_answer.AnswerError, match="only a go"):
        review_answer.answer("a", "pivot", "x", "Billy", "PC", 5)


def test_pivot_starts_the_rounds_again_but_not_the_bill(desk):
    desk.settings["rounds"] = 1
    desk.script(("fix first", 0.5), ("ship", 0.5))
    desk.queued()
    review_answer.answer("a", "pivot", "only the CLI", "Billy", "card")
    assert (desk.change.rounds, desk.change.cost) == (0, 0.5)
    assert desk.change.goal == "only the CLI"
    assert desk.queued()[1] == "a"
    assert (desk.change.rounds, desk.change.cost) == (1, 1.0)


def test_a_loop_by_hand_counts_but_has_its_own_limits(desk):
    desk.script(("ship", 1.9), ("ship", 1.0))
    desk.queued()
    commit(desk.wt, "more")
    loop = review_loop.Loop("a", str(desk.wt), "a", 2, 5.0)
    review_loop.start(loop, desk.world, review.Scope())
    assert loop.reason.startswith("reviewer says ship")
    assert (desk.change.rounds, desk.change.cost) == (2, pytest.approx(2.9))


@pytest.mark.parametrize("how", ["ff", "squash"])
def test_after_it_lands_the_next_work_on_the_branch_is_a_new_change(desk, how):
    desk.script(("fix first", 1.9), ("ship", 0.1))
    desk.queued()
    loop = review_loop.get("a")
    assert review_loop.waits_for_billy(loop)
    assert desk.change.cost == 1.9
    if how == "ff":
        git(desk.repo, "merge", "-q", "--ff-only", "x")
    else:
        git(desk.repo, "merge", "-q", "--squash", "x")
        git(desk.repo, "commit", "-q", "-m", "squashed")
    assert (desk.change.rounds, desk.change.cost) == (0, 0.0)
    assert not review_loop.waits_for_billy(loop)
    git(desk.wt, "reset", "-q", "--hard", "main")
    assert desk.queued()[1] == "a"
    assert desk.change.cost == 0.1


def test_a_new_branch_name_does_not_buy_a_new_budget(desk):
    desk.script(("fix first", 1.9))
    desk.queued()
    git(desk.wt, "checkout", "-q", "-b", "x2")
    assert desk.change.cost == 1.9
    assert "needs Billy's answer" in desk.queued()[0]
    assert review_loop.waits_for_billy(review_loop.get("a"))


def test_another_task_in_the_same_folder_is_another_change(desk):
    desk.script(("fix first", 1.9), ("ship", 0.1))
    desk.queued()
    git(desk.wt, "checkout", "-q", "-b", "other", "main")
    assert desk.change.cost == 0.0
    with pytest.raises(review_answer.AnswerError, match="no review loop of a waits"):
        review_answer.answer("a", "go", None, "Billy", "card")
    assert work_feed._elsewhere(review_loop.get("a")) == "another branch"
    assert desk.queued()[1] == "a"


def test_an_unreadable_record_is_no_fresh_start(desk):
    desk.script(("ship", 1.9))
    desk.queued()
    (review_change._dir() / f"{desk.change.key}.json").write_text("{not json")
    with pytest.raises(ValueError, match="Expecting"):
        desk.queued()
    assert len(desk.world.started) == 1


def test_a_deleted_branchs_totals_are_forgotten_at_server_start(desk):
    desk.script(("ship", 1.0))
    desk.queued()
    key = desk.change.key
    review_change.sweep()
    assert review_change.load(key).cost == 1.0
    git(desk.repo, "worktree", "remove", "--force", str(desk.wt))
    review_change.sweep()
    assert review_change.load(key).cost == 1.0  # the branch is still there
    git(desk.repo, "branch", "-D", "x")
    review_change.sweep()
    assert review_change.load(key).cost == 0.0


def test_a_queued_loop_takes_the_repos_model(desk):
    desk.settings["model"] = "opus"
    desk.script(("ship", 0.1))
    desk.queued()
    assert review_loop.get("a").model == "opus"


def on_main(desk, tmp_path, remote):
    """Session ``a`` in the main checkout, on main."""
    desk.wt = desk.repo
    if remote:
        git(tmp_path, "init", "-q", "--bare", "-b", "main", "up.git")
        git(desk.repo, "remote", "add", "origin", str(tmp_path / "up.git"))
        git(desk.repo, "push", "-q", "origin", "main")
        git(desk.repo, "remote", "set-head", "origin", "main")


@pytest.mark.parametrize("committed_first", [True, False])
def test_on_main_a_change_lands_when_it_is_pushed(desk, tmp_path, committed_first):
    on_main(desk, tmp_path, remote=True)
    desk.script(("ship", 0.5), ("ship", 0.5))
    if not committed_first:
        (desk.repo / "first").write_text("edited")
    assert desk.queued(new_work=committed_first)[1] == "a"
    if not committed_first:
        commit(desk.repo, "later")
    assert desk.change.cost == 0.5  # not pushed yet
    git(desk.repo, "push", "-q", "origin", "main")
    assert (desk.change.rounds, desk.change.cost) == (0, 0.0)
    assert desk.queued()[1] == "a"
    assert desk.change.cost == 0.5


def test_on_a_main_without_a_remote_committing_is_landing_but_answers_nothing(desk, tmp_path):
    on_main(desk, tmp_path, remote=False)
    desk.script(("ship", 0.5), ("fix first", 0.5))
    (desk.repo / "first").write_text("edited")
    desk.queued(new_work=False)
    assert desk.change.cost == 0.5
    commit(desk.repo, "one")
    assert desk.change.cost == 0.0
    (desk.repo / "first").write_text("again")
    desk.queued(new_work=False)
    commit(desk.repo, "two")
    assert desk.change.cost == 0.5
    assert review_loop.waits_for_billy(review_loop.get("a"))


def test_an_older_loop_counts_once_he_answers_it(desk):
    desk.script(("ship", 0.3))
    old = review_loop.Loop("a", str(desk.wt), "a", 2, 2.0, state="done", reason="cost limit")
    old.rounds, old.cost = [{"round": 1, "cost": 0.4, "findings": [], "verdict": "fix first"}], 0.4
    commit(desk.wt, "work")
    review_loop._loops["a"] = old
    review_answer.answer("a", "go", None, "Billy", "card")
    assert (desk.change.rounds, desk.change.cost) == (1, 0.4)
    assert review_auto.tick() == "a"
    assert (desk.change.rounds, desk.change.cost) == (2, pytest.approx(0.7))


def test_a_loop_that_failed_before_it_began_counts_after_a_go(desk, monkeypatch):
    real = review_auto.whole_change

    def too_far(_w):
        raise review.ReviewError("too many commits")

    monkeypatch.setattr(review_auto, "whole_change", too_far)
    (desk.wt / "first").write_text("edited")
    loop = review_loop.Loop("a", "", "a", 1, 0.0, auto=True)
    review_auto._prepare(loop)
    review_loop.fail(loop, "could not start")
    monkeypatch.setattr(review_auto, "whole_change", real)
    desk.script(("ship", 0.3))
    review_answer.answer("a", "go", None, "Billy", "card")
    review_auto.tick()
    assert (desk.change.rounds, desk.change.cost) == (1, 0.3)


def test_a_raise_of_a_loop_by_hand_leaves_the_changes_own(desk):
    desk.script(("fix first", 0.9))
    commit(desk.wt, "work")
    loop = review_loop.Loop("a", str(desk.wt), "a", 2, 1.0)
    review_loop.start(loop, desk.world, review.Scope())
    review_answer.answer("a", "go", None, "Billy", "card", 3)
    assert (loop.cost_limit, desk.change.cap, desk.change.cap_raised) == (3, 2.0, False)
    assert review_answer._raised(loop)


def test_stop_ends_the_loop_even_when_the_record_cant_be_read(desk):
    commit(desk.wt, "work")
    loop = review_loop.Loop("a", str(desk.wt), "a", 1, 2.0, stop_requested=True)
    loop.change = review_change.key_of(str(desk.wt))
    path = review_change._dir() / f"{loop.change}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json")
    assert review_loop.drive(loop, desk.world, review.Scope()).state == "done"


def test_uncommitted_work_taken_to_a_new_branch_keeps_its_totals(desk):
    desk.script(("ship", 0.5))
    (desk.wt / "first").write_text("edited")
    desk.queued(new_work=False)
    git(desk.wt, "checkout", "-q", "-b", "other")
    assert desk.change.cost == 0.5


@pytest.mark.parametrize("then", ["stop", "pivot"])
def test_a_go_can_be_taken_back_while_it_waits_in_line(desk, then):
    desk.script(("fix first", 0.1), ("ship", 0.1))
    desk.queued()
    review_answer.answer("a", "go", None, "Billy", "card")
    with pytest.raises(review_answer.AnswerError, match="waits for its turn"):
        review_answer.answer("a", "go", None, "Billy", "card")
    review_answer.answer("a", then, "x", "Billy", "card")
    assert review_auto.waiting() == []
    assert review_auto.tick() is None
    assert len(desk.world.started) == 1


def test_a_review_that_failed_is_paid_for_too(desk, monkeypatch):
    def fails(key, *_a):
        desk.world.jobs[key] = review.Job("error", "claude", "t", error="budget", cost_usd=0.7)

    monkeypatch.setattr(desk.world, "start_review", fails)
    desk.queued()
    assert (desk.change.rounds, desk.change.cost) == (0, 0.7)


def test_a_card_stays_when_the_record_cant_be_read(desk, monkeypatch):
    desk.script(("fix first", 0.1))
    desk.queued()
    monkeypatch.setattr(work_feed, "_changes_seen", {})
    (review_change._dir() / f"{desk.change.key}.json").write_text("{not json")
    assert work_feed._elsewhere(review_loop.get("a")) is None


def test_a_review_still_running_when_the_loop_stops_is_paid_for(desk, monkeypatch):
    jobs = {}

    def start(key, *_a):
        desk.world.jobs[key] = jobs[key] = review.Job("running", "claude", "t")
        review_loop.request_stop(key)

    monkeypatch.setattr(desk.world, "start_review", start)
    desk.queued()
    assert review_loop.get("a").reason == "stopped by you"
    assert desk.change.cost == 0
    jobs["a"].cost_usd, jobs["a"].state = 0.6, "ready"
    for _ in range(100):
        if desk.change.cost:
            break
        time.sleep(0.05)
    assert (desk.change.cost, review_loop.get("a").cost) == (0.6, 0.6)


def test_a_go_for_a_worktrees_loop_leaves_the_sessions_own_request(desk):
    commit(desk.wt, "work")
    assert "queued, 0 ahead" in review_auto.on_stage("a", "queued", time.time())
    other = review_loop.Loop("folder-x", str(desk.wt), "a", 1, 2.0, state="done", reason="x")
    assert review_auto.carry_on(other) == 1
    assert [review_auto._key(e) for e in review_auto._line] == ["a", "folder-x"]
    assert "queued, 0 ahead" in review_auto.on_stage("a", "queued", time.time())
    review_auto.on_stage("a", "building", time.time())
    assert [review_auto._key(e) for e in review_auto._line] == ["folder-x"]
    assert "queued, 1 ahead" in review_auto.on_stage("a", "queued", time.time())
    review_auto.take_out(other)
    assert [review_auto._key(e) for e in review_auto._line] == ["a"]


def test_the_panel_opens_when_the_record_cant_be_read(desk):
    from lumbergh.routers.review import _loop_view

    desk.script(("fix first", 0.1))
    desk.queued()
    (review_change._dir() / f"{desk.change.key}.json").write_text("{not json")
    assert "record can't be read" in _loop_view("a")["asks"]


@pytest.mark.parametrize("during", ["a review", "a stopped loop's review", "a reply", "nothing"])
def test_a_review_cut_off_by_a_restart_is_flagged_not_forgotten(desk, monkeypatch, during):
    saved = {}

    def cut(key):  # what is on disk at this moment is all the next server has
        saved[key] = (review_loop._dir() / f"{key}.json").read_text()

    if during == "a reply":
        desk.script(("fix first", 0.1), answers=[("R1: wrong - no", False)])
        monkeypatch.setattr(
            desk.world, "reply", lambda *_a: cut("a") or ("R1: withdrawn - ok", 0.1)
        )
    elif during == "nothing":
        desk.script(("ship", 0.1))
    else:

        def start(key, *_a):
            desk.world.jobs[key] = review.Job("running", "claude", "t")

        def sleep(_s):
            cut("a")
            review_loop.request_stop("a")

        monkeypatch.setattr(desk.world, "start_review", start)
        monkeypatch.setattr(desk.world, "sleep", sleep)
    desk.queued()
    if during != "nothing" and not during.startswith("a stopped"):
        (review_loop._dir() / "a.json").write_text(saved["a"])
    restart()
    loop = review_loop.get("a")
    assert loop.uncounted == (0 if during == "nothing" else 1)
    if during in ("a review", "a reply"):
        assert "cost is not known or counted" in review_loop.ask(loop)
    restart()
    assert review_loop.get("a").uncounted == loop.uncounted  # counted once


def test_the_card_knows_when_the_raise_is_spent(desk):
    from lumbergh.routers.review import _loop_view

    desk.script(("ship", 1.5), ("ship", 1.5))
    desk.queued()
    desk.queued()
    assert (_loop_view("a")["needs_cap"] is not None, _loop_view("a")["cap_used"]) == (True, False)
    review_answer.answer("a", "go", None, "Billy", "card", 3.5)
    review_auto.tick()
    desk.queued()
    assert (_loop_view("a")["needs_cap"] is not None, _loop_view("a")["cap_used"]) == (True, True)


def rename(desk, to="x2"):
    git(desk.wt, "branch", "-m", to)


@pytest.mark.parametrize("amended", [False, True])
def test_a_branch_renamed_before_a_restart_keeps_its_totals_and_still_waits(desk, amended):
    desk.script(("fix first", 1.9))
    desk.queued()
    rename(desk)
    if amended:  # the commit that was seen is on no branch any more
        git(desk.wt, "commit", "-q", "--amend", "-m", "said better")
    restart()
    review_change.sweep()
    assert (desk.change.branch, desk.change.rounds, desk.change.cost) == ("x2", 1, 1.9)
    loop = review_loop.get("a")
    assert review_loop.waits_for_billy(loop)
    assert loop.change == desk.change.key


@pytest.mark.parametrize("gone", [False, True])
def test_one_renamed_and_then_left_keeps_its_record_until_it_lands(desk, gone):
    desk.script(("fix first", 1.9))
    desk.queued()
    key = desk.change.key
    rename(desk)
    if gone:
        git(desk.repo, "worktree", "remove", "--force", str(desk.wt))
    else:
        git(desk.wt, "checkout", "-q", "-b", "other", "main")
    restart()
    review_change.sweep()
    assert review_change.load(key).cost == 1.9
    assert review_loop.waits_for_billy(review_loop.get("a"))
    git(desk.repo, "merge", "-q", "--ff-only", "x2")
    review_change.sweep()
    assert review_change.load(key).cost == 0.0


def test_a_branch_whose_name_was_once_renamed_away_hands_nothing_over(desk):
    """Branch y was called x long ago; the x reviewed here is another one, still there."""
    git(desk.wt, "branch", "-m", "y")
    git(desk.wt, "checkout", "-q", "-b", "x", "main")
    desk.script(("fix first", 1.9))
    desk.queued()
    git(desk.wt, "checkout", "-q", "y")
    assert desk.change.cost == 0.0


@pytest.mark.parametrize("how", ["says no", "is too slow"])
def test_when_git_cant_tell_the_record_and_the_question_stay(desk, monkeypatch, how):
    desk.script(("fix first", 1.9))
    desk.queued()
    key = desk.change.key
    real = subprocess.run

    def broken(cmd, **kw):
        if cmd[0] != "git":
            return real(cmd, **kw)
        if how == "is too slow":
            raise subprocess.TimeoutExpired(cmd, 1)
        return subprocess.CompletedProcess(cmd, 128, "", "fatal: unable to read the repo")

    with monkeypatch.context() as m:
        m.setattr(review.subprocess, "run", broken)
        restart()
        review_change.sweep()
        with pytest.raises((review.ReviewError, subprocess.SubprocessError)):
            review_change.of(str(desk.wt))  # not a new change with a new budget
    assert review_change.load(key).cost == 1.9
    assert review_loop.waits_for_billy(review_loop.get("a"))


def test_a_detached_change_is_forgotten_only_with_its_folder(desk):
    git(desk.wt, "checkout", "-q", "--detach")
    desk.script(("fix first", 1.9))
    desk.queued()
    key = desk.change.key
    assert desk.change.branch.startswith("detached:")
    git(desk.wt, "checkout", "-q", "-b", "other", "main")
    review_change.sweep()
    assert review_change.load(key).cost == 1.9
    git(desk.repo, "worktree", "remove", "--force", str(desk.wt))
    review_change.sweep()
    assert review_change.load(key).cost == 0.0


def renamed_long_ago(desk, old, new):
    when = {**os.environ, "GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z"}
    who = ["-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(
        ["git", "-C", str(desk.wt), *who, "branch", "-m", old, new], check=True, env=when
    )


def test_an_old_rename_of_a_reused_name_keeps_nothing_and_hands_nothing_over(desk):
    renamed_long_ago(desk, "x", "y")
    git(desk.wt, "checkout", "-q", "-b", "x", "main")
    desk.script(("fix first", 1.9))
    desk.queued()
    key = desk.change.key
    git(desk.wt, "checkout", "-q", "y")
    git(desk.repo, "branch", "-D", "x")
    assert desk.change.cost == 0.0  # y is not the x that was reviewed
    review_change.sweep()
    assert review_change.load(key).cost == 0.0


@pytest.mark.parametrize("how", ["ff", "squash"])
def test_one_renamed_amended_and_left_lands_with_its_new_branch(desk, how):
    desk.script(("fix first", 1.9))
    desk.queued()
    key = desk.change.key
    rename(desk)
    (desk.wt / "more").write_text("more")
    git(desk.wt, "add", "-A")
    git(desk.wt, "commit", "-q", "--amend", "-m", "said better")
    git(desk.wt, "checkout", "-q", "-b", "other", "main")
    review_change.sweep()
    assert review_change.load(key).cost == 1.9
    if how == "ff":
        git(desk.repo, "merge", "-q", "--ff-only", "x2")
    else:
        commit(desk.repo, "meanwhile")
        git(desk.repo, "merge", "-q", "--squash", "x2")
        git(desk.repo, "commit", "-q", "-m", "squashed")
    review_change.sweep()
    assert review_change.load(key).cost == 0.0
    assert not review_loop.waits_for_billy(review_loop.get("a"))


@pytest.mark.parametrize("asked", ["--git-common-dir", "--show-toplevel"])
def test_a_repo_git_cant_name_is_no_new_change(desk, monkeypatch, asked):
    git(desk.wt, "checkout", "-q", "--detach")
    real = review_repos._rev_parse
    monkeypatch.setattr(
        review_repos, "_rev_parse", lambda w, what: None if what == asked else real(w, what)
    )
    with pytest.raises(review.ReviewError, match="can't say"):
        review_change.of(str(desk.wt))


def git_breaks(monkeypatch, desk, start):
    """Git fails from the moment the review ``start`` runs has ended."""

    def broken(*_a):
        raise review.ReviewError("git branch failed: index is on fire")

    def run(key, *a):
        start(key, *a)
        monkeypatch.setattr(review_change, "_identity", broken)

    monkeypatch.setattr(desk.world, "start_review", run)


def paid():
    (path,) = review_change._dir().glob("*.json")
    return review_change.load(path.stem)


@pytest.mark.parametrize("before", [0, 1])
def test_a_git_failure_as_a_review_ends_still_counts_it(desk, monkeypatch, before):
    desk.script(*[("ship", 0.3)] * (before + 1))
    for _ in range(before):
        desk.queued()
    with monkeypatch.context() as m:
        git_breaks(m, desk, desk.world.start_review)
        desk.queued()
    assert (paid().rounds, paid().cost) == (before + 1, pytest.approx(0.3 * (before + 1)))
    assert desk.change.cost == pytest.approx(0.3 * (before + 1))
    assert review_loop.get("a").reason.startswith("reviewer says ship")


@pytest.mark.parametrize("budget", ["readable", "unreadable"])
def test_a_git_failure_never_hides_why_a_review_failed(desk, monkeypatch, budget):
    def fails(key, *_a):
        desk.world.jobs[key] = review.Job("error", "claude", "t", error="no login", cost_usd=0.7)
        if budget == "unreadable":
            (path,) = review_change._dir().glob("*.json")
            path.write_text("{not json")

    with monkeypatch.context() as m:
        git_breaks(m, desk, fails)
        desk.queued()
    loop = review_loop.get("a")
    assert loop.reason.startswith("the review failed: no login")
    assert loop.cost == 0.7
    assert ("not in the change's total" in loop.reason) is (budget == "unreadable")
    if budget == "readable":
        assert paid().cost == 0.7
