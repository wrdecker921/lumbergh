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
    replies: list = field(default_factory=list)  # scripted reviewer replies: (text, cost)
    asked: list = field(default_factory=list)  # (prompt, budget) of each reply asked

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

    def reply(self, _workdir, prompt, budget, should_stop):
        self.asked.append((prompt, budget))
        self.should_stop = should_stop
        text, cost = self.replies.pop(0)
        if isinstance(text, Exception):
            raise text
        return text, cost

    def reopen(self, key):
        self.jobs[key].state = "ready"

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
    world = World(
        reviews=[("fix first", 0.1)] * 3,
        answers=[(wrong, False)],
        replies=[("R1: withdrawn - right, line 4", 0.05)],
    )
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
        reviews=[("fix first", 0.1), ("ship", 0.1)],
        answers=[(FIXED, True), (CHECKED, False)],
        replies=[("R1: withdrawn - line 4 covers it", 0.05)],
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


WRONG = FIXED.replace("confirmed - fixed in abc", "wrong - the guard on line 4 covers it")


def test_the_reviewer_replies_once_to_a_finding_the_session_called_wrong():
    world = World(
        reviews=[("fix first", 0.3)] * 3,
        answers=[(WRONG, False)],
        replies=[("R1: withdrawn - line 4 does cover it", 0.05)],
    )
    loop = _run(world)
    assert len(world.asked) == 1
    prompt, budget = world.asked[0]
    assert "session says wrong - the guard on line 4 covers it" in prompt
    assert budget == pytest.approx(1.0)  # the reply cap: plenty of the limit left
    assert loop.rounds[0]["outcomes"] == {
        "R1": {"state": "withdrawn", "why": "line 4 does cover it"}
    }
    assert loop.rounds[0]["reply_cost"] == pytest.approx(0.05)
    assert loop.cost == pytest.approx(0.35)
    assert loop.reason == "the session rejected every finding; the reviewer withdrew 1, disputed 0"


def test_a_finding_that_stands_is_disputed_and_goes_to_billy_without_another_turn():
    world = World(
        reviews=[("fix first", 0.3)] * 3,
        answers=[(WRONG, False)],
        replies=[("R1: stands - b.py:9 calls it with None", 0.05)],
    )
    loop = _run(world)
    assert len(world.handed) == 1  # nothing more typed into the session
    assert loop.rounds[0]["outcomes"]["R1"]["state"] == "disputed"
    assert loop.reason.endswith("; 1 disputed finding needs you")


def test_the_next_round_is_told_what_was_withdrawn_and_disputed():
    two = (
        "Answer to review x\nR1: wrong - covered at a.py:4\nR2: confirmed - fixed in abc\n"
        "Review feedback: none\nNEEDS FROM BILLY: none"
    )
    world = World(
        reviews=[("fix first", 0.1), ("ship", 0.1)],
        answers=[(two, True)],
        replies=[("R1: withdrawn - a.py:4 covers it", 0.05)],
        clean_ship=True,
    )
    orig = world.start_review

    def start(*a):
        job = orig(*a)
        if len(world.started) == 1:
            job.findings = [
                {"id": "R1", "severity": "should", "text": "the guard"},
                {"id": "R2", "severity": "nit", "text": "a name"},
            ]
        return job

    world.start_review = start
    _run(world)
    note = world.started[1]["note"]
    assert (
        "R1 (should): the guard - session: wrong, covered at a.py:4; reviewer withdrew it" in note
    )
    assert "do not raise it again without new evidence" in note
    assert note.index("say whether it is now fixed") < note.index("Round 1 R1")


def test_no_reply_when_the_cost_limit_has_too_little_left():
    world = World(reviews=[("fix first", 0.05)] * 3, answers=[(WRONG, False)])
    loop = _run(world, cost_limit=0.12)
    assert world.asked == []
    assert loop.rounds[0]["reply_skipped"] == "cost limit"
    assert loop.rounds[0]["outcomes"]["R1"]["state"] == "disputed"


def test_a_reply_never_gets_more_budget_than_the_limit_leaves():
    world = World(
        reviews=[("fix first", 0.2)] * 3,
        answers=[(WRONG, False)],
        replies=[("R1: withdrawn - fine", 0.1)],
    )
    _run(world, cost_limit=0.5)
    # What is left (0.30) less a reserve, as a run can overshoot its cap by a turn.
    assert world.asked[0][1] == pytest.approx(0.2)


def test_a_failed_reply_leaves_the_findings_disputed_and_counts_what_it_cost():
    from lumbergh import review_reply

    world = World(
        reviews=[("fix first", 0.2)] * 3,
        answers=[(WRONG, False)],
        replies=[(review_reply.ReplyFailed("budget reached", 0.3), None)],
    )
    loop = _run(world)
    assert loop.rounds[0]["outcomes"]["R1"] == {
        "state": "disputed",
        "stood": False,
        "why": "no reply: budget reached",
    }
    assert loop.cost == pytest.approx(0.5)


def test_confirmed_findings_need_no_reply():
    world = World(
        reviews=[("fix first", 0.1), ("ship", 0.1)], answers=[(FIXED, True)], clean_ship=True
    )
    loop = _run(world)
    assert world.asked == []
    assert "outcomes" not in loop.rounds[0]


def test_a_standing_finding_is_left_alone_next_round_and_an_unweighed_one_is_not():
    two = (
        "Answer to review x\nR1: wrong - covered at a.py:4\nR2: unsure - maybe\n"
        "Review feedback: none\nNEEDS FROM BILLY: none"
    )
    world = World(
        reviews=[("fix first", 0.1), ("ship", 0.1)],
        answers=[(two, True)],
        replies=[("R1: stands - b.py:9 passes None", 0.05)],
        clean_ship=True,
    )
    orig = world.start_review

    def start(*a):
        job = orig(*a)
        if len(world.started) == 1:
            job.findings = [
                {"id": "R1", "severity": "blocker", "text": "the guard"},
                {"id": "R2", "severity": "should", "text": "a cache"},
            ]
        return job

    world.start_review = start
    loop = _run(world)
    note = world.started[1]["note"]
    assert (
        "R1 (blocker): the guard - session: wrong, covered at a.py:4; disputed, now with Billy"
        in note
    )
    assert "R2 (should): a cache - session: unsure, maybe; the reviewer did not weigh" in note
    assert "judge it afresh" in note
    # R2 was judged afresh by round 2, so only the one the reviewer stood by is left.
    assert loop.reason.endswith("; 1 disputed finding needs you (1 blocker)")


def test_stop_during_the_reply_ends_the_loop():
    world = World(
        reviews=[("fix first", 0.1)] * 3,
        answers=[(FIXED.replace("confirmed - fixed in abc", "wrong - no"), True)],
        replies=[("R1: withdrawn - fine", 0.05)],
    )
    loop = review_loop.Loop(key="s", workdir="/w", session="s", max_rounds=3, cost_limit=5.0)
    orig = world.reply

    def reply(*a):
        out = orig(*a)
        loop.stop_requested = True
        assert world.should_stop() is True  # the reply is handed the loop's Stop
        return out

    world.reply = reply
    review_loop.drive(loop, world, scope=review_loop.review.Scope())
    assert loop.reason == "stopped by you"
    assert len(world.started) == 1


def test_the_next_round_note_keeps_its_instructions_and_newest_rounds_when_cut():
    loop = review_loop.Loop(key="s", workdir="/w", session="s", max_rounds=5, cost_limit=5.0)
    for n in (1, 2, 3):
        loop.rounds.append(
            {
                "round": n,
                "findings": [
                    {
                        "id": f"R{i}",
                        "severity": "should",
                        "text": f"round {n} thing {i} " + "x" * 120,
                    }
                    for i in range(1, 8)
                ],
            }
        )
    note = review_loop._recheck_note(loop)
    assert len(note) <= review_loop.NOTE_MAX
    assert note.startswith("This is round 4 of a review loop.")
    assert "Round 3 R7" in note
    assert "earlier rounds left out" in note


def test_a_long_newest_round_keeps_every_finding_and_outcome_when_cut():
    loop = review_loop.Loop(key="s", workdir="/w", session="s", max_rounds=5, cost_limit=5.0)
    findings = [{"id": f"R{i}", "severity": "should", "text": "y" * 140} for i in range(1, 7)]
    loop.rounds.append(
        {
            "round": 1,
            "findings": findings,
            "answers": [
                {"id": f["id"], "verdict": "wrong", "evidence": "e" * 300} for f in findings
            ],
            "outcomes": {f["id"]: {"state": "withdrawn", "why": "w" * 300} for f in findings},
        }
    )
    note = review_loop._recheck_note(loop)
    assert len(note) <= review_loop.NOTE_MAX
    for i in range(1, 7):
        assert f"Round 1 R{i}" in note
    assert note.count("reviewer withdrew it") == 6
    assert "left out" not in note


def test_an_unweighed_finding_a_later_round_judged_no_longer_needs_billy():
    # Round 1's reply failed, so R1 was "judge it afresh"; round 2 judged it and said ship.
    world = World(
        reviews=[("fix first", 0.1), ("ship", 0.1)],
        answers=[(FIXED.replace("confirmed - fixed in abc", "unsure - maybe"), True)],
        replies=[(review_loop.review_reply.ReplyFailed("budget reached", 0.1), None)],
        clean_ship=True,
    )
    loop = _run(world)
    assert loop.rounds[0]["outcomes"]["R1"]["stood"] is False
    assert "disputed" not in loop.reason


def test_a_finding_the_reviewer_stood_by_still_needs_billy_after_later_rounds():
    world = World(
        reviews=[("fix first", 0.1), ("ship", 0.1)],
        answers=[(FIXED.replace("confirmed - fixed in abc", "unsure - maybe"), True)],
        replies=[("R1: stands - a.py:3 still fails", 0.05)],
        clean_ship=True,
    )
    loop = _run(world)
    assert loop.reason.endswith("; 1 disputed finding needs you")


# -- the line for Billy when a loop ends needing him --


def test_a_round_limit_asks_billy_naming_the_round_and_what_is_open():
    world = World(reviews=[("fix first", 0.1)] * 2, answers=[(FIXED, True)])
    line = review_loop.ask(_run(world, max_rounds=2))
    assert line == "review loop stopped in round 2 of 2: reached 2 rounds. 1 open: thing 2"


def test_a_cost_limit_asks_billy():
    world = World(reviews=[("fix first", 1.0)])
    line = review_loop.ask(_run(world, cost_limit=1.5))
    assert "round 1 of 3: cost limit" in line
    assert "1 open: thing 1" in line


def test_needs_from_billy_asks_what_the_session_asked():
    text = "Answer to review x\nR1: confirmed - it\nNEEDS FROM BILLY:\n- keep the **old** name?"
    line = review_loop.ask(_run(World(reviews=[("fix first", 0.1)], answers=[(text, True)])))
    assert line.endswith("(NEEDS FROM BILLY). keep the old name?")


def test_all_rejected_no_answer_and_a_failure_ask_billy():
    rejected = World(
        reviews=[("fix first", 0.1)], answers=[(CHECKED, False)], replies=[("R1: stands - no", 0.1)]
    )
    assert "rejected every finding. 1 open: thing 1" in review_loop.ask(_run(rejected))
    silent = _run(World(reviews=[("fix first", 0.1)]), answer_timeout=5)
    assert "no answer from the session in time" in review_loop.ask(silent)
    failed = review_loop.ask(_run(World(reviews=[])))  # start_review raises
    assert "the loop failed" in failed
    assert "round 1 of 3" in failed
    assert "no review was finished" in failed


def test_a_review_whose_findings_cannot_be_read_is_not_called_clean():
    world = World(reviews=[("fix first", 0.1)])
    world.on_round = lambda _n: world.jobs["s"].findings.clear()
    line = review_loop.ask(_run(world, max_rounds=1))
    assert "no open findings" not in line
    assert line.endswith("no findings could be read from the last review: /r/review-1.md")


def test_a_clean_ship_and_a_stop_ask_nothing():
    assert review_loop.ask(_run(World(reviews=[("ship", 0.1)], clean_ship=True))) is None
    checked = FIXED.replace("fixed in abc", "a nit")
    assert review_loop.ask(_run(World(reviews=[("ship", 0.1)], answers=[(checked, False)]))) is None
    loop = review_loop.Loop("s", "/w", "s", 3, 2.0, state="done", reason="stopped by you")
    assert review_loop.ask(loop) is None


def test_a_ship_whose_findings_nobody_answered_asks_billy():
    silent = _run(World(reviews=[("ship", 0.1)]), answer_timeout=5)
    never_idle = _run(World(reviews=[("ship", 0.1)], busy_for=10**6), idle_timeout=5)
    for loop in (silent, never_idle):
        assert "1 open: thing 1" in review_loop.ask(loop)
    silent.stop_requested = True
    assert review_loop.ask(silent) is None


def test_commits_made_after_a_ship_ask_billy():
    line = review_loop.ask(_run(World(reviews=[("ship", 0.1)], answers=[(FIXED, True)])))
    assert line.endswith("the last commits are not reviewed")


def test_an_interrupted_loop_keeps_the_time_it_was_found():
    """Each restart gave it a new end time, which would ask again what Billy had answered."""
    review_loop._save(review_loop.Loop("s", "/w", "s", 3, 2.0, round=2))
    review_loop.reset()
    first = review_loop.get("s")
    assert "round 2 of 3: the server restarted" in review_loop.ask(first)
    review_loop.reset()
    assert review_loop.get("s").finished_at == first.finished_at


def test_loops_a_restart_cut_are_ended_at_server_start_not_at_the_first_look():
    review_loop._save(review_loop.Loop("s", "/w", "s", 3, 2.0, round=2))
    review_loop._save(review_loop.Loop("t", "/w", "t", 3, 2.0, state="done", finished_at="x"))
    (review_loop._dir() / "bad.json").write_text("[")
    review_loop.reset()
    review_loop.mark_interrupted()
    on_disk = review_loop.json.loads((review_loop._dir() / "s.json").read_text())
    assert on_disk["state"] == "interrupted"
    assert on_disk["finished_at"]
    assert review_loop.get("t").finished_at == "x"


def test_live_ports_pass_the_checks_setting_on(monkeypatch):
    seen = {}
    monkeypatch.setattr(review_loop.review, "start", lambda *_a, **kw: seen.update(kw))
    review_loop.LivePorts(None, run_checks=False).start_review("s", "/w", None, None)
    assert seen["run_checks"] is False
