"""The reviewer's one reply to the session's answers (QUA-332): prompt and parsing."""

import pytest

from lumbergh import review_reply

FINDINGS = [
    {"id": "R1", "severity": "should", "text": "**should** - the guard misses an empty list"},
    {"id": "R2", "severity": "nit", "text": "**nit** - rename tally to total"},
    {"id": "R3", "severity": "blocker", "text": "**blocker** - the cache is never cleared"},
]
ANSWERS = [
    {"id": "R1", "verdict": "wrong", "evidence": "line 12 returns early on an empty list"},
    {"id": "R2", "verdict": "confirmed", "evidence": "renamed in abc"},
    {"id": "R3", "verdict": "unsure", "evidence": "only cleared on restart, may be fine"},
]


def test_only_findings_the_session_called_wrong_or_unsure_are_contested():
    items = review_reply.contested(FINDINGS, ANSWERS)
    assert [i["id"] for i in items] == ["R1", "R3"]
    assert items[0]["evidence"] == "line 12 returns early on an empty list"
    assert "guard misses an empty list" in items[0]["finding"]


def test_the_prompt_carries_the_review_and_each_contested_answer():
    text = review_reply.prompt(
        "## Verdict\n**fix first**", review_reply.contested(FINDINGS, ANSWERS)
    )
    assert "## Verdict\n**fix first**" in text
    assert "R1 (should): " in text
    assert "session says wrong - line 12 returns early" in text
    assert "R2" not in text.split("## Contested findings", 1)[1]
    assert "Repeating the finding is not new evidence" in text


def test_a_reply_withdraws_or_stands_and_silence_is_a_dispute():
    reply = (
        "R1: withdrawn - the early return on line 12 covers it\n"
        "some chatter\n"
        "R9: stands - not contested, ignored\n"
    )
    out = review_reply.parse(reply, ["R1", "R3"])
    assert out == {
        "R1": {"state": "withdrawn", "why": "the early return on line 12 covers it"},
        "R3": {"state": "disputed", "stood": False, "why": "the reviewer did not answer it"},
    }
    out = review_reply.parse("R3: **stands** - store.py:40 never clears on logout", ["R3"])
    assert out == {
        "R3": {"state": "disputed", "stood": True, "why": "store.py:40 never clears on logout"}
    }


def test_the_parser_takes_common_forms_and_never_crosses_a_line():
    text = (
        "- R1: withdrawn \u2014 fair point\n"
        "R2 (should): stands - b.py:3 still fails\n"
        "R3: withdrawn\n"
        "- R4: stands - c.py:1\n"
    )
    out = review_reply.parse(text, ["R1", "R2", "R3", "R4"])
    assert out["R1"] == {"state": "withdrawn", "why": "fair point"}
    assert out["R2"]["stood"] is True
    assert out["R3"]["why"] == "the reviewer did not answer it"  # not R4's line
    assert out["R4"] == {"state": "disputed", "stood": True, "why": "c.py:1"}


def test_contradictory_lines_are_not_a_withdrawal():
    out = review_reply.parse("R1: withdrawn - ok\nR1: stands - no, a.py:2", ["R1"])
    assert out["R1"]["state"] == "disputed"
    assert out["R1"]["stood"] is False


def test_an_answer_to_a_finding_the_review_does_not_have_is_not_contested():
    items = review_reply.contested(FINDINGS, [{"id": "R9", "verdict": "wrong", "evidence": "?"}])
    assert items == []


def test_the_budget_keeps_a_reserve_and_rounds_down():
    assert review_reply.budget_for(5.0) == 1.0
    assert review_reply.budget_for(0.356) == 0.25


class _FakePopen:
    seen: list = []
    cwds: list = []

    def __init__(self, cmd, **kw):
        _FakePopen.seen.append(cmd)
        self.cwds.append(kw.get("cwd"))
        self.returncode = 0

    def communicate(self, _input):
        return ('{"result": "R1: withdrawn - ok"}', "")

    def kill(self):
        pass


def test_run_passes_its_budget_charges_the_budget_when_no_cost_is_reported_and_unlocks(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(review_reply.review, "review_root", lambda w: f"{w}/root")
    monkeypatch.setattr(review_reply.subprocess, "Popen", _FakePopen)
    text, cost = review_reply.run(str(tmp_path), "ask", 0.37)
    cmd = _FakePopen.seen[-1]
    assert cmd[cmd.index("--max-budget-usd") + 1] == "0.37"
    assert _FakePopen.cwds[-1] == f"{tmp_path}/root"  # the worktree's root, see review_root
    assert text == "R1: withdrawn - ok"
    assert cost == 0.37  # ran, reported no cost: charged its whole budget
    assert not review_reply.review._lock.locked()


def test_a_reply_that_ran_and_failed_is_charged_and_unlocks(monkeypatch, tmp_path):
    class Broken(_FakePopen):
        def communicate(self, _input):
            return ("not json", "")

    monkeypatch.setattr(review_reply.review, "review_root", lambda w: w)
    monkeypatch.setattr(review_reply.subprocess, "Popen", Broken)
    with pytest.raises(review_reply.ReplyFailed) as e:
        review_reply.run(str(tmp_path), "ask", 0.5)
    assert e.value.cost == 0.5
    assert not review_reply.review._lock.locked()


def test_stop_before_the_reply_starts_runs_nothing(monkeypatch, tmp_path):
    _FakePopen.seen = []
    monkeypatch.setattr(review_reply.subprocess, "Popen", _FakePopen)
    with pytest.raises(review_reply.review.ReviewError, match="stopped"):
        review_reply.run(str(tmp_path), "ask", 0.5, should_stop=lambda: True)
    assert _FakePopen.seen == []
    assert not review_reply.review._lock.locked()
