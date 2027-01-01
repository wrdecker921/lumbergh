"""Rounds and cost belong to the change (a branch), across every review loop on it."""

import subprocess
import time

import pytest

from lumbergh import (
    review,
    review_answer,
    review_auto,
    review_change,
    review_loop,
    review_pr,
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
    for module in (review_auto, review_change, review_repos, review):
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
    for module in (review_auto, review_loop, review):
        module.reset()
    yield d
    for module in (review_auto, review_loop, review):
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
