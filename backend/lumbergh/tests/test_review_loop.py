"""Review loops: review, the session fixes what it confirms, review again, within limits.

The loop is driven against a fake world: reviews finish instantly with a scripted
verdict and cost, the session's answer is scripted, and HEAD moves when it "commits".
"""

from dataclasses import dataclass, field

import pytest

from lumbergh import review_loop
from lumbergh.review import Job


@dataclass
class World:
    """Scripted reviews and answers. Each review: (verdict, cost). Each answer: text, and
    whether the session committed anything while fixing."""

    reviews: list[tuple[str, float]]
    answers: list[tuple[str, bool]] = field(default_factory=list)
    head_n: int = 0
    jobs: dict = field(default_factory=dict)
    started: list[dict] = field(default_factory=list)
    handed: list[str] = field(default_factory=list)
    clock: float = 0.0
    busy_for: int = 0  # hand-backs refused as busy before one goes through
    on_round: object = None
    clean_ship: bool = False  # a "ship" review lists no findings

    # -- the ports the loop uses --
    def start_review(self, key, workdir, note, scope):
        verdict, cost = self.reviews[len(self.started)]
        self.started.append({"note": note, "scope": scope})
        n = len(self.started)
        job = Job(
            state="ready",
            reviewer="claude",
            started_at="t",
            path=f"/r/review-{n}.md",
            review=f"## Verdict\n**{verdict}**\n\n## Findings\nR1. should - thing {n}\n",
            cost_usd=cost,
            head=self.head(workdir),
            base="base0",
            findings=[]
            if verdict == "ship" and self.clean_ship
            else [{"id": "R1", "severity": "should", "title": f"thing {n}"}],
        )
        self.jobs[key] = job
        if self.on_round:
            self.on_round(n)
        return job

    def job(self, key):
        return self.jobs.get(key)

    def hand_back(self, key, _session, prompt):
        if self.busy_for:
            self.busy_for -= 1
            raise review_loop.NotIdleError("busy")
        self.handed.append(prompt)
        job = self.jobs[key]
        job.state = "sent"
        if self.answers:
            text, commits = self.answers.pop(0)
            if commits:
                self.head_n += 1
            job.state = "answered"
            job.answers = review_loop.review.parse_answers(text)[0]
            job.response_text = text

    def response(self, job):
        return getattr(job, "response_text", "")

    def head(self, _workdir):
        return f"h{self.head_n}"

    def sleep(self, s):
        self.clock += s

    def now(self):
        return self.clock


FIXED = "Answer to review x\nR1: confirmed - fixed in abc\nReview feedback: none\nNEEDS FROM BILLY: none"


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    monkeypatch.setattr(review_loop, "_dir", lambda: tmp_path / "loops")
    review_loop.reset()
    yield
    review_loop.reset()


def _run(world, **kw):
    loop = review_loop.Loop(
        key="s",
        workdir="/w",
        session="s",
        max_rounds=kw.pop("max_rounds", 3),
        cost_limit=kw.pop("cost_limit", 5.0),
    )
    review_loop.drive(loop, world, scope=review_loop.review.Scope(), **kw)
    return loop


def test_it_stops_when_the_reviewer_says_ship():
    world = World(reviews=[("fix first", 0.2), ("ship", 0.2)], answers=[(FIXED, True)])
    loop = _run(world)
    assert loop.state == "done"
    assert "ship" in loop.reason
    assert len(loop.rounds) == 2
    assert loop.cost == pytest.approx(0.4)


def test_it_stops_at_the_round_limit_with_findings_still_open():
    world = World(reviews=[("fix first", 0.1)] * 3, answers=[(FIXED, True)] * 3)
    loop = _run(world, max_rounds=2)
    assert len(world.started) == 2
    assert "2 rounds" in loop.reason
    # The last review is not handed back: the loop is over, the user decides.
    assert len(world.handed) == 1


def test_it_stops_before_a_round_that_would_pass_the_cost_limit():
    world = World(reviews=[("fix first", 0.8)] * 3, answers=[(FIXED, True)] * 3)
    loop = _run(world, cost_limit=1.0)
    assert len(world.started) == 1
    assert "cost" in loop.reason
    assert loop.cost == pytest.approx(0.8)


def test_a_decision_for_billy_ends_the_loop():
    asks = FIXED.replace("NEEDS FROM BILLY: none", "NEEDS FROM BILLY:\n- keep the old API?")
    world = World(reviews=[("fix first", 0.1)] * 3, answers=[(asks, True)])
    loop = _run(world)
    assert len(world.started) == 1
    assert "needs your decision" in loop.reason


def test_a_session_that_rejects_every_finding_ends_the_loop():
    wrong = FIXED.replace("confirmed - fixed in abc", "wrong - the guard on line 4 covers it")
    world = World(reviews=[("fix first", 0.1)] * 3, answers=[(wrong, False)])
    loop = _run(world)
    assert "rejected every finding" in loop.reason


def test_a_round_with_no_new_commits_ends_the_loop():
    world = World(reviews=[("fix first", 0.1)] * 3, answers=[(FIXED, False)])
    loop = _run(world)
    assert "no new commits" in loop.reason


def test_later_rounds_review_the_whole_change_and_recheck_earlier_findings():
    world = World(reviews=[("fix first", 0.1), ("ship", 0.1)], answers=[(FIXED, True)])
    _run(world)
    second = world.started[1]
    assert second["scope"].kind == "since"
    assert second["scope"].commit == "base0"
    assert "thing 1" in second["note"]
    assert "fixed, still open or worse" in second["note"]
    assert "unless you have new evidence" in second["note"]


def test_the_loop_hand_back_says_fix_confirmed_findings_and_never_push():
    world = World(reviews=[("fix first", 0.1), ("ship", 0.1)], answers=[(FIXED, True)])
    _run(world)
    prompt = world.handed[0]
    assert "/r/review-1.md" in prompt
    assert "Answer to review review-1" in prompt
    assert "Never push" in prompt
    assert prompt.startswith("Mode: loop, round 1 of 3. ")
    # Not every fix has a test that fits (a comment, docs, YAML): the check that proves it.
    assert "where one fits (else the check that proves it" in prompt


def test_the_hand_back_names_the_folder_to_fix_in():
    # A worktree reviewed as a folder, fixed by a session whose own folder is the main
    # checkout: the fixes must land where the reviewed change is.
    world = World(reviews=[("fix first", 0.1), ("ship", 0.1)], answers=[(FIXED, True)])
    loop = review_loop.Loop(
        key="folder-x",
        workdir="/p/kricanovo-wt/stretch",
        session="kricanovo",
        max_rounds=2,
        cost_limit=2.0,
    )
    review_loop.drive(loop, world, scope=review_loop.review.Scope())
    assert "/p/kricanovo-wt/stretch" in world.handed[0]
    assert "not in any other checkout" in world.handed[0]


def test_a_busy_session_is_waited_for_then_handed_the_review():
    world = World(reviews=[("fix first", 0.1), ("ship", 0.1)], answers=[(FIXED, True)], busy_for=2)
    loop = _run(world)
    assert loop.state == "done"
    assert "ship" in loop.reason


def test_no_answer_in_time_ends_the_loop():
    world = World(reviews=[("fix first", 0.1)] * 2, answers=[])
    loop = _run(world, answer_timeout=60)
    assert "no answer" in loop.reason


def test_stop_ends_the_loop_at_the_next_check():
    world = World(reviews=[("fix first", 0.1)] * 3, answers=[(FIXED, True)] * 3)

    def stop_after_first(n):
        if n == 1:
            review_loop.request_stop("s")

    world.on_round = stop_after_first
    loop = _run(world)
    assert loop.reason == "stopped by you"
    assert len(world.started) == 1


def test_a_loop_running_when_the_server_stopped_comes_back_interrupted():
    loop = review_loop.Loop(key="s", workdir="/w", session="s", max_rounds=3, cost_limit=2.0)
    review_loop._save(loop)
    review_loop.reset()
    back = review_loop.get("s")
    assert back.state == "interrupted"
    assert "restarted" in back.reason


def test_limits_are_kept_in_range():
    with pytest.raises(review_loop.LoopError):
        review_loop.check_limits(0, 2.0)
    with pytest.raises(review_loop.LoopError):
        review_loop.check_limits(6, 2.0)
    with pytest.raises(review_loop.LoopError):
        review_loop.check_limits(2, 0)
    with pytest.raises(review_loop.LoopError):
        review_loop.check_limits(2, 21)
    review_loop.check_limits(1, 0.5)


CHECKED = "Answer to review x\nR1: wrong - line 4 covers it\nReview feedback: none\nNEEDS FROM BILLY: none"


def test_a_ship_with_findings_left_goes_back_to_confirm_or_reject_changing_nothing():
    world = World(
        reviews=[("fix first", 0.1), ("ship", 0.1)], answers=[(FIXED, True), (CHECKED, False)]
    )
    loop = _run(world)
    assert len(world.handed) == 2
    last = world.handed[1]
    assert last.startswith("Mode: loop finished, reviewer says ship, confirm or reject only. ")
    assert "Change nothing" in last
    assert "/r/review-2.md" in last
    assert (
        loop.reason == "reviewer says ship after 2 rounds; 1 finding left, handed back: 0 confirmed"
    )
    assert loop.rounds[-1]["answers"] == [
        {"id": "R1", "verdict": "wrong", "evidence": "line 4 covers it"}
    ]


def test_a_ship_with_no_findings_ends_quietly():
    world = World(reviews=[("ship", 0.1)], clean_ship=True)
    loop = _run(world)
    assert world.handed == []
    assert loop.reason == "reviewer says ship after 1 round"


def test_a_ship_whose_findings_get_no_answer_still_ends_and_says_so():
    world = World(reviews=[("ship", 0.1)])
    loop = _run(world, answer_timeout=5)
    assert len(world.handed) == 1
    assert loop.reason == (
        "reviewer says ship after 1 round; 1 finding left, handed back, no answer from the session in time"
    )


def test_the_loop_says_when_its_last_review_did_not_see_every_file():
    world = World(reviews=[("ship", 0.1)], clean_ship=True)
    orig = world.start_review

    def start(*a):
        job = orig(*a)
        job.cut_files = ["big.sql", "notes.md (cut short: the first 10 of 99 characters are shown)"]
        return job

    world.start_review = start
    loop = _run(world)
    assert loop.reason == "reviewer says ship after 1 round; 2 files not fully reviewed (too big)"
    assert loop.rounds[0]["cut"] == 2


def test_the_loop_says_what_it_is_waiting_for():
    # A hand-back blocked by a busy session showed no sign of it.
    world = World(reviews=[("fix first", 0.1), ("ship", 0.1)], answers=[(FIXED, True)], busy_for=2)
    seen = []
    orig = world.hand_back

    def hand_back(key, session, prompt):
        seen.append(review_loop.get(key).waiting)
        return orig(key, session, prompt)

    world.hand_back = hand_back
    world.on_round = lambda _n: seen.append("review")
    loop = _run(world)
    assert seen[:3] == ["review", "the session to be idle", "the session to be idle"]
    assert loop.waiting is None  # a finished loop waits for nothing


def test_round_two_works_with_findings_as_the_review_parses_them():
    # parse_findings gives id, severity and text, no title: round 2 crashed on it.
    world = World(reviews=[("fix first", 0.1), ("fix first", 0.1)], answers=[(FIXED, True)])
    orig = world.start_review

    def start(*a):
        job = orig(*a)
        job.findings = review_loop.review.parse_findings(job.review)
        return job

    world.start_review = start
    loop = _run(world, max_rounds=2)
    assert "failed" not in loop.reason
    assert "thing 1" in world.started[1]["note"]


def test_stop_during_the_ship_hand_back_says_so():
    world = World(reviews=[("ship", 0.1)], busy_for=1000)
    loop = review_loop.Loop(key="s", workdir="/w", session="s", max_rounds=3, cost_limit=5.0)
    orig = world.sleep

    def sleep(s):
        loop.stop_requested = True
        orig(s)

    world.sleep = sleep
    review_loop.drive(loop, world, scope=review_loop.review.Scope())
    assert (
        loop.reason
        == "reviewer says ship after 1 round; 1 finding left, not handed back: stopped by you"
    )


def test_a_ship_hand_back_that_cannot_be_sent_keeps_the_verdict():
    world = World(reviews=[("ship", 0.1)])

    def hand_back(*_a):
        raise review_loop.LoopError("no live session named s")

    world.hand_back = hand_back
    loop = _run(world)
    assert loop.reason == (
        "reviewer says ship after 1 round; 1 finding left, not handed back: no live session named s"
    )
