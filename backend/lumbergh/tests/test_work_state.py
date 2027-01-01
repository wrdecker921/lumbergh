"""work_state: a table of fact combinations and the stage and flags each must give."""

import pytest

from lumbergh import work_state as ws

NOW = 1_000_000.0


def facts(**kw):
    base = {
        "name": "tp-41-saved-search",
        "kind": "code",
        "type": "worktree",
        "branch": "tp-41-saved-search",
        "alive": True,
        "state": "idle",
        "state_since": NOW - 60,
        "activity_at": NOW - 60,
    }
    return {**base, **kw}


def loop(state, reason=None, rounds=1, waiting=None, finished=NOW - 100):
    return {
        "state": state,
        "reason": reason,
        "rounds": rounds,
        "waiting": waiting,
        "started_at": NOW - 2000,
        "finished_at": finished if state != "running" else None,
    }


def job(state, verdict=None, started=NOW - 500, finished=NOW - 400, error=None):
    return {
        "state": state,
        "verdict": verdict,
        "started_at": started,
        "finished_at": finished if state != "running" else None,
        "error": error,
        "findings": 2,
    }


def said(stage, at=NOW - 30, note=None, needs_you=None):
    return {"stage": stage, "at": at, "note": note, "needs_you": needs_you}


working = {"state": "working", "state_since": NOW - 10}

# (id, facts, stage, by, needs_you on, problem on)
TABLE = [
    ("default is building", facts(), "building", "derived", False, False),
    (
        "a brief nobody started is up next",
        facts(has_brief=True, delivered=False),
        "next",
        "derived",
        False,
        False,
    ),
    (
        "a started brief is building",
        facts(has_brief=True, delivered=True),
        "building",
        "derived",
        False,
        False,
    ),
    ("a running review job", facts(job=job("running")), "review", "derived", False, False),
    (
        "a loop waiting for its review",
        facts(loop=loop("running", waiting="the review")),
        "review",
        "derived",
        False,
        False,
    ),
    (
        "a loop waiting for the session's answer",
        facts(loop=loop("running", waiting="the session's answer")),
        "fixing",
        "derived",
        False,
        False,
    ),
    ("a review handed back", facts(job=job("sent")), "fixing", "derived", False, False),
    (
        "working after a review came back",
        facts(job=job("answered"), **working),
        "fixing",
        "derived",
        False,
        False,
    ),
    (
        "review results in, not handed back",
        facts(job=job("ready", verdict="fix")),
        "review",
        "derived",
        False,
        False,
    ),
    (
        "a single review saying ship",
        facts(job=job("ready", verdict="ship")),
        "ready",
        "derived",
        False,
        False,
    ),
    (
        "a loop that ended in ship",
        facts(loop=loop("done", "reviewer says ship after 2 rounds", rounds=2)),
        "ready",
        "derived",
        False,
        False,
    ),
    ("a SHIP receipt for the tip", facts(receipt="SHIP"), "ready", "derived", False, False),
    (
        "prod contains the tip",
        facts(shipped=True, receipt="SHIP"),
        "shipped",
        "derived",
        False,
        False,
    ),
    (
        "a dismissed review counts for nothing",
        facts(job=job("dismissed")),
        "building",
        "derived",
        False,
        False,
    ),
    # said
    ("said wins over the default", facts(said=said("queued")), "queued", "said", False, False),
    (
        "said wins over older evidence",
        facts(job=job("sent"), said=said("review")),
        "review",
        "said",
        False,
        False,
    ),
    (
        "newer evidence beats an older said",
        facts(job=job("running", started=NOW - 5), said=said("building", at=NOW - 60)),
        "review",
        "derived",
        False,
        False,
    ),
    (
        "a said stage a day old gives way",
        facts(said=said("ready", at=NOW - ws.SAID_MAX_AGE - 1)),
        "building",
        "derived",
        False,
        False,
    ),
    (
        "shipped beats any said stage",
        facts(shipped=True, said=said("fixing")),
        "shipped",
        "derived",
        False,
        False,
    ),
    # needs you
    (
        "a blocked prompt needs you, stage unchanged",
        facts(state="blocked", job=job("sent")),
        "fixing",
        "derived",
        True,
        False,
    ),
    (
        "said --needs-you",
        facts(said=said("fixing", needs_you="OK to rename a public API?")),
        "fixing",
        "said",
        True,
        False,
    ),
    (
        "said --needs-you is answered by a prompt after the asking turn",
        facts(
            said={**said("fixing", at=NOW - 30, needs_you="ok?"), "turn_ended_at": NOW - 25},
            prompt_at=NOW - 10,
            **working,
        ),
        "fixing",
        "said",
        False,
        False,
    ),
    (
        "a loop ending NEEDS FROM BILLY",
        facts(loop=loop("done", "the session needs your decision (NEEDS FROM BILLY)")),
        "building",
        "derived",
        True,
        False,
    ),
    (
        "a merged PR waiting for ship",
        facts(receipt="SHIP", pr_waiting=True),
        "ready",
        "derived",
        True,
        False,
    ),
    # problems
    (
        "agent error keeps its stage",
        facts(state="error", job=job("sent")),
        "fixing",
        "derived",
        False,
        True,
    ),
    ("a session not running", facts(alive=False), "building", "derived", False, True),
    (
        "a failed review",
        facts(job=job("error", error="timed out")),
        "building",
        "derived",
        False,
        True,
    ),
    (
        "a loop interrupted by a restart",
        facts(loop=loop("interrupted", "the server restarted during the loop")),
        "building",
        "derived",
        False,
        True,
    ),
    (
        "a loop whose review failed",
        facts(loop=loop("done", "the review failed: boom")),
        "building",
        "derived",
        False,
        True,
    ),
    (
        "a said stage after the failure clears it",
        facts(job=job("error", error="x"), said=said("building", at=NOW - 10)),
        "building",
        "said",
        False,
        False,
    ),
    (
        "20 minutes working with no activity",
        facts(activity_at=NOW - ws.QUIET_PROBLEM_SECS - 1, **working),
        "building",
        "derived",
        False,
        True,
    ),
    (
        "a long build that keeps emitting events is fine",
        facts(activity_at=NOW - 5, state="working", state_since=NOW - 3600),
        "building",
        "derived",
        False,
        False,
    ),
    (
        "idle for hours is not a problem",
        facts(activity_at=NOW - 7200, state_since=NOW - 7200),
        "building",
        "derived",
        False,
        False,
    ),
    (
        "quiet while in review is not this problem",
        facts(job=job("running"), activity_at=NOW - 7200, **working),
        "review",
        "derived",
        False,
        False,
    ),
]


@pytest.mark.parametrize(
    ("f", "stage", "by", "needs", "problem"),
    [row[1:] for row in TABLE],
    ids=[row[0] for row in TABLE],
)
def test_stage_and_flags(f, stage, by, needs, problem):
    item = ws.derive(f, NOW)
    assert (item["stage"], item["by"]) == (stage, by)
    assert item["needs_you"]["on"] is needs, item["needs_you"]
    assert item["problem"]["on"] is problem, item["problem"]


def test_flags_say_why():
    item = ws.derive(facts(state="blocked", needs_answer="asks which port to use"), NOW)
    assert item["needs_you"]["why"] == "asks which port to use"
    item = ws.derive(facts(activity_at=NOW - 25 * 60, **working), NOW)
    assert item["problem"]["why"] == "no activity for 25 min"


def test_blurb_is_the_said_note_else_the_last_reply():
    reply = "Fixed both findings and pushed the branch. Then I tidied the tests up a bit more."
    assert (
        ws.derive(facts(last_reply=reply), NOW)["blurb"]
        == "Fixed both findings and pushed the branch."
    )
    noted = facts(last_reply=reply, said=said("fixing", note="Renaming after your answer"))
    assert ws.derive(noted, NOW)["blurb"] == "Renaming after your answer"
    assert len(ws.derive(facts(last_reply="word " * 100), NOW)["blurb"]) <= ws.BLURB_MAX


def test_record_carries_ticket_and_rounds():
    item = ws.derive(facts(loop=loop("running", waiting="the review", rounds=2)), NOW)
    assert item["ticket"] == "TP-41"
    assert item["rounds"] == 2
    assert ws.derive(facts(branch="feature/qua-348-comms"), NOW)["ticket"] == "QUA-348"


@pytest.mark.parametrize(
    ("f", "role"),
    [
        (facts(), "item"),
        (facts(kind="coordinator", name="bill", type="direct", branch=None), "strip"),
        (facts(kind="research", type="direct", branch=None), "strip"),
        (facts(kind="journal", type="direct", branch=None), "strip"),
        (facts(type="direct", branch=None), "none"),
        (facts(kind="upkeep"), "none"),
    ],
)
def test_role(f, role):
    assert ws.role_of(f) == role


@pytest.mark.parametrize(
    ("name", "workdir", "stored", "kind"),
    [
        ("bill", None, None, "coordinator"),
        ("lumbergh-coordinator", None, None, "coordinator"),
        ("daily-journal", None, None, "journal"),
        ("x", "/home/u/second-brain", None, "journal"),
        ("explore-pricing", None, None, "research"),
        ("lumbergh-friction", None, None, "upkeep"),
        ("tp-41", None, None, "code"),
        ("tp-41", None, "research", "research"),
    ],
)
def test_kind_matches_the_frontend_rules(name, workdir, stored, kind):
    assert ws.kind_of(name, workdir, stored) == kind


def test_a_newer_review_beats_a_loop_that_ended_in_ship():
    f = facts(
        loop=loop("done", "reviewer says ship after 1 round", finished=NOW - 900),
        job=job("running", started=NOW - 10),
    )
    assert ws.derive(f, NOW)["stage"] == "review"


@pytest.mark.parametrize(
    "reason",
    [
        "reviewer says ship after 1 round; 1 disputed finding needs you",
        "reviewer says ship after 2 rounds; 2 disputed findings need you",
        "the session needs your decision (NEEDS FROM BILLY)",
    ],
)
def test_a_loop_that_leaves_something_for_you_raises_needs_you(reason):
    """Review r1: one disputed finding is worded "needs you", which "need you" missed."""
    item = ws.derive(facts(loop=loop("done", reason)), NOW)
    assert item["needs_you"]["on"] is True


# --- review r2 ------------------------------------------------------------------------


def test_a_ship_verdict_is_for_the_tip_it_reviewed():
    """r2: a later change committed after a ship verdict went back to Ready unreviewed."""
    shipped_loop = {**loop("done", "reviewer says ship after 1 round"), "head": "aaa"}
    assert ws.derive(facts(loop=shipped_loop, head="aaa"), NOW)["stage"] == "ready"
    assert ws.derive(facts(loop=shipped_loop, head="bbb"), NOW)["stage"] == "building"
    shipped_job = {**job("ready", verdict="ship"), "head": "aaa"}
    assert ws.derive(facts(job=shipped_job, head="aaa"), NOW)["stage"] == "ready"
    assert ws.derive(facts(job=shipped_job, head="bbb"), NOW)["stage"] == "building"


def test_a_newer_finished_review_beats_a_loop_that_ended_in_ship():
    f = facts(
        loop=loop("done", "reviewer says ship after 1 round", finished=NOW - 900),
        job=job("sent", started=NOW - 300, finished=NOW - 200),
    )
    assert ws.derive(f, NOW)["stage"] == "fixing"


def test_an_answered_question_stays_answered_once_the_session_rests_again():
    """r2/r4: the answer is a prompt after the asking turn ended, kept with the session,
    so it holds once the session rests again and whether or not a board was open."""
    asked = {**said("fixing", at=NOW - 600, needs_you="OK to rename?"), "turn_ended_at": NOW - 590}
    assert ws.derive(facts(said=asked), NOW)["needs_you"]["on"] is True
    assert ws.derive(facts(said=asked, prompt_at=NOW - 595), NOW)["needs_you"]["on"] is True
    assert ws.derive(facts(said=asked, prompt_at=NOW - 100), NOW)["needs_you"]["on"] is False


def test_a_question_said_mid_turn_is_not_answered_by_that_turn():
    """The asking turn's own later tool calls are not an answer: no Stop yet, no answer."""
    asked = said("fixing", at=NOW - 600, needs_you="?")
    assert ws.derive(facts(said=asked, prompt_at=NOW - 100), NOW)["needs_you"]["on"] is True


def test_the_screen_guessing_working_after_a_restart_answers_nothing():
    """r3: a restarted monitor calls every pane working at first, stamped now."""
    asked = {**said("fixing", at=NOW - 600, needs_you="?"), "turn_ended_at": NOW - 590}
    f = facts(said=asked, state="working", state_since=NOW - 2)
    assert ws.derive(f, NOW)["needs_you"]["on"] is True


def test_input_from_lumbergh_answers_a_session_without_hooks():
    asked = said("fixing", at=NOW - 600, needs_you="?")
    assert ws.derive(facts(said=asked, input_at=NOW - 700), NOW)["needs_you"]["on"] is True
    assert ws.derive(facts(said=asked, input_at=NOW - 100), NOW)["needs_you"]["on"] is False


@pytest.mark.parametrize(
    "since",
    [
        {"prompt_at": NOW - 100},
        {"input_at": NOW - 100},
        {"prompt_at": NOW - 100, "state": "working", "state_since": NOW - 90},
        {"said": said("building", at=NOW - 60)},
        {"said": said("queued", at=NOW - 60), "in_line": True},
        {"job": job("running", started=NOW - 30)},
    ],
)
def test_only_a_recorded_answer_clears_a_loops_needs_you(since):
    """Typing in the pane, a stage the session says, or another review is not approval."""
    ended = loop("done", "the session needs your decision (NEEDS FROM BILLY)", finished=NOW - 600)
    assert ws.derive(facts(loop=ended, **since), NOW)["needs_you"]["on"] is True
    for answer in ("go", "stop", "pivot"):
        f = facts(loop={**ended, "answer": answer}, **since)
        assert ws.derive(f, NOW)["needs_you"]["on"] is False


def test_a_shipped_change_asks_nothing_more():
    ended = loop("done", "the session needs your decision (NEEDS FROM BILLY)", finished=NOW - 600)
    f = facts(loop=ended, shipped=True, shipped_at=NOW - 10)
    assert ws.derive(f, NOW)["needs_you"]["on"] is False


def test_a_ship_that_left_files_unreviewed_is_a_problem():
    """r3: "; N files not fully reviewed (too big)" went to Ready with no warning."""
    reason = "reviewer says ship after 1 round; 3 files not fully reviewed (too big)"
    item = ws.derive(facts(loop=loop("done", reason)), NOW)
    assert item["stage"] == "ready"
    assert item["problem"] == {
        "on": True,
        "why": "partly reviewed: 3 files not fully reviewed (too big)",
    }


def test_a_ship_receipt_newer_than_a_said_stage_wins():
    """r4: the receipt had no time, so any said stage under a day old beat it."""
    f = facts(said=said("fixing", at=NOW - 600), receipt="SHIP", receipt_at=NOW - 60)
    assert ws.derive(f, NOW)["stage"] == "ready"
    f = facts(said=said("fixing", at=NOW - 30), receipt="SHIP", receipt_at=NOW - 60)
    assert ws.derive(f, NOW)["stage"] == "fixing"


@pytest.mark.parametrize(
    ("waiting", "stage"),
    [
        ("the review", "review"),
        ("the reviewer's reply", "review"),
        ("the session to be idle", "fixing"),
        ("the session's answer", "fixing"),
    ],
)
def test_a_running_loop_is_in_review_while_the_reviewer_has_the_work(waiting, stage):
    """While the loop waits on the reviewer (its review, or its reply to the session's
    answers), the card is In review; while it waits on the session, it is Fixing."""
    assert ws.derive(facts(loop=loop("running", waiting=waiting)), NOW)["stage"] == stage


def test_a_loops_line_for_you_is_the_reason_shown():
    line = "review loop stopped in round 3 of 3: reached 3 rounds. 1 open: R1"
    for state in ("done", "interrupted"):
        ended = {**loop(state, "reached 3 rounds; still open"), "ask": line}
        ended |= {"open": [{"id": "R1"}], "review": "/r.md", "diff": "/session/x?tab=git"}
        # Shown even while the session is stopped at its own list of questions.
        for state_now in ("idle", "blocked"):
            assert ws.derive(facts(loop=ended, state=state_now), NOW)["needs_you"] == {
                "on": True,
                "why": line,
                "answers": ["go", "stop", "pivot"],
                "findings": [{"id": "R1"}],
                "review": "/r.md",
                "diff": "/session/x?tab=git",
            }


def test_a_queued_review_that_ran_no_longer_shows_queued():
    """A loop that ends short of a ship left its card in Waiting for review forever."""
    before = said("queued", at=NOW - 300)
    ended = {**loop("done", "reached 3 rounds", finished=NOW - 100), "ask": "x"}
    assert ws.derive(facts(said=before), NOW)["stage"] == "queued"
    assert ws.derive(facts(said=before, loop=ended), NOW)["stage"] == "building"
    again = said("queued", at=NOW - 50)
    assert ws.derive(facts(said=again, loop=ended), NOW)["stage"] == "queued"


def test_a_request_made_during_a_loop_that_shipped_older_work_still_shows_queued():
    shipped = {**loop("done", "reviewer says ship after 1 round", finished=NOW - 20), "head": "a"}
    f = facts(said=said("queued"), loop=shipped, head="b", in_line=True)
    assert ws.derive(f, NOW)["stage"] == "queued"


def test_queued_said_after_a_limit_is_no_answer_from_billy():
    ended = {**loop("done", "cost limit: $2", finished=NOW - 100), "ask": "x"}
    f = facts(said=said("queued", at=NOW - 50), loop=ended)
    assert ws.derive(f, NOW)["needs_you"]["on"] is True
    assert ws.derive({**f, "prompt_at": NOW - 80}, NOW)["needs_you"]["on"] is True


def test_queued_said_after_an_interrupted_loop_leaves_its_problem_up():
    f = facts(said=said("queued", at=NOW - 50), loop=loop("interrupted", "restarted"))
    assert ws.derive(f, NOW)["problem"]["on"] is True
    assert ws.derive({**f, "in_line": True}, NOW)["problem"]["on"] is False


def test_queued_said_while_fixing_does_not_hide_the_running_loop():
    f = facts(said=said("queued"), loop=loop("running", waiting="the session's answer"))
    assert ws.derive(f, NOW)["stage"] == "fixing"


def test_a_said_ask_carries_its_files_and_only_it_does():
    asked = {**said("building", needs_you="this layout?"), "attach": ["/m/mock.png"]}
    want = {"on": True, "why": "this layout?", "attach": ["/m/mock.png"]}
    assert ws.derive(facts(said=asked), NOW)["needs_you"] == want
    assert "attach" not in ws.derive(facts(said=asked, state="blocked"), NOW)["needs_you"]
