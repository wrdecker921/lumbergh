"""Carrying a laptop's logs to the desktop (QUA-313): the sender against the real receiver.

The laptop side is made up: a temporary home and config folder stand in for the laptop, and
the "ssh" command is the receiver itself run with --from, as the forced command would."""

import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from lumbergh import log_carry

RECEIVER = Path(__file__).resolve().parents[3] / "local" / "lb-gripe-receive"
SENDER = "laptop-test"
# A made-up password, put together at run time so no secret scanner reads one in this file.
PW = "hunt" + "er22"
LOGIN = "bob" + ":" + PW
# The real scanner, kept for the tests that run it; the others use a stand-in that finds
# FAKE_SECRET, so they need no scanner installed.
REAL_SCAN = log_carry._scan
FAKE_SECRET = "FAKE" + "-SECRET-" + "Zx9QwErTy7"


def _fake_scan(texts):
    out = {}
    for i, t in enumerate(texts):
        if m := re.search(re.escape(FAKE_SECRET) + r"\w*", t):
            out[i] = [("fake-rule", m.group(0))]
    return out


def _real_scanner():
    try:
        log_carry._scanner()
    except log_carry.ScanError:
        return False
    return True


needs_scanner = pytest.mark.skipif(not _real_scanner(), reason="the pinned scanner is not here")


@pytest.fixture
def laptop(tmp_path, monkeypatch):
    home = tmp_path / "home"
    cfg = tmp_path / "config"
    inbox = tmp_path / "desk" / "lb-inbox" / "gripes"
    (home / ".claude" / "worklog").mkdir(parents=True)
    (cfg / "claude-telemetry").mkdir(parents=True)
    monkeypatch.setattr(log_carry, "CONFIG_DIR", cfg)
    monkeypatch.setattr(log_carry, "_home", lambda: home)
    monkeypatch.setattr(log_carry, "_scan", _fake_scan)
    # The session-file numbers read only the made-up laptop's files and write in its config.
    from lumbergh import session_numbers

    monkeypatch.setattr(session_numbers, "source", lambda: home / ".claude" / "projects")
    monkeypatch.setattr(session_numbers, "CONFIG_DIR", cfg)
    cmds = [[sys.executable, str(RECEIVER), "--inbox", str(inbox), "--from", SENDER]]
    monkeypatch.setattr(log_carry.gripe, "_commands", lambda _cfg: cmds)
    return {
        "home": home,
        "cfg": cfg,
        "desk": inbox.parent.parent / "lb-logs" / SENDER,
        "cmds": cmds,
    }


CFG = {"mode": "ssh", "targets": ["u@desk"]}


def _worklog(laptop, *docs, name="worklog.jsonl"):
    with (laptop["home"] / ".claude" / "worklog" / name).open("a") as f:
        for d in docs:
            f.write(json.dumps(d) + "\n")


def _day(offset: int) -> str:
    return (datetime.now(UTC).date() - timedelta(days=offset)).isoformat()


def _telemetry(laptop, day, *docs):
    (laptop["cfg"] / "claude-telemetry" / f"{day}.jsonl").write_text(
        "".join(json.dumps(d) + "\n" for d in docs)
    )


def _desk_lines(laptop, kind):
    folder = laptop["desk"] / kind
    return [
        json.loads(ln) for f in sorted(folder.glob("*.jsonl")) for ln in f.read_text().splitlines()
    ]


def test_all_three_go_and_telemetry_identity_never_crosses(laptop):
    _worklog(laptop, {"v": 4, "host": "lap", "goal": "fix the widget"})
    _worklog(laptop, {"q": "how does the queue work", "host": "lap"}, name="questions.jsonl")
    who = {"user.email": "someone@example.com", "user.account_uuid": "u1", "organization.id": "o1"}
    # Two days back: one day back may still be today by the laptop's own clock.
    _telemetry(laptop, _day(2), {"name": "claude_code.cost.usage", "value": 0.2, **who})
    _telemetry(laptop, _day(0), {"name": "today, not finished", "value": 1})
    out = log_carry.send(CFG)
    assert out.startswith("sent logs-")
    assert _desk_lines(laptop, "worklog") == [{"v": 4, "host": "lap", "goal": "fix the widget"}]
    assert _desk_lines(laptop, "questions")[0]["q"] == "how does the queue work"
    days = sorted(p.name for p in (laptop["desk"] / "claude-telemetry").glob("*.jsonl"))
    assert days == [f"{_day(2)}.jsonl"]  # today is not finished
    text = (laptop["desk"] / "claude-telemetry" / days[0]).read_text()
    assert "someone@example.com" not in text
    assert "account" not in text
    assert "organization" not in text
    assert json.loads(text)["value"] == 0.2


def test_only_new_lines_go_and_nothing_new_sends_nothing(laptop):
    _worklog(laptop, {"n": 1})
    log_carry.send(CFG)
    assert log_carry.send(CFG).startswith("nothing new to send")
    _worklog(laptop, {"n": 2})
    log_carry.send(CFG)
    assert sorted(d["n"] for d in _desk_lines(laptop, "worklog")) == [1, 2]


def test_a_resend_after_a_lost_answer_never_duplicates(laptop):
    _worklog(laptop, {"n": 1})
    _telemetry(laptop, _day(2), {"name": "x", "value": 1})
    real = laptop["cmds"][0]
    # The desktop stores it, but its answer never reaches the laptop.
    laptop["cmds"][0] = ["sh", "-c", '"$@" >/dev/null; exit 255', "sh", *real]
    assert log_carry.send(CFG).startswith("not sent (kept to send again)")
    laptop["cmds"][0] = real
    assert log_carry.send(CFG).startswith("sent logs-")
    assert [d["n"] for d in _desk_lines(laptop, "worklog")] == [1]
    assert len(list((laptop["desk"] / "worklog").iterdir())) == 1
    assert len(_desk_lines(laptop, "claude-telemetry")) == 1
    assert log_carry.send(CFG).startswith("nothing new to send")


def test_a_flagged_line_is_held_and_the_rest_goes(laptop):
    _worklog(
        laptop,
        {"n": 1, "goal": "plain"},
        {"n": 2, "note": "token = " + FAKE_SECRET},
        {"n": 3, "note": "ask jane.doe@example.org"},
        {"n": 4, "note": "call 555-123-4567"},
    )
    assert log_carry.send(CFG).endswith("; 3 line(s) held back here (see: held)")
    assert [d["n"] for d in _desk_lines(laptop, "worklog")] == [1]
    held = log_carry.held()
    assert sorted(h["why"].split(":")[0] for h in held) == sorted(
        [
            "looks like a secret (the secret check)",
            "has an email address",
            "has a phone, card, account or social security number",
        ]
    )
    assert len(held) == 3
    phone = next(h for h in held if "phone" in h["why"])
    mail = next(h for h in held if "email" in h["why"])
    log_carry.release(phone["id"])
    log_carry.drop(mail["id"])
    log_carry.send(CFG)
    assert sorted(d["n"] for d in _desk_lines(laptop, "worklog")) == [1, 4]
    assert {h["id"] for h in log_carry.held()} == {
        next(h for h in held if "secret" in h["why"])["id"]
    }


def test_a_word_of_the_laptops_own_list_holds_a_line(laptop):
    (laptop["cfg"] / "log-carry").mkdir()
    (laptop["cfg"] / "log-carry" / "hold-words.txt").write_text("# names\nAcmeCorp\n")
    _worklog(laptop, {"n": 1, "goal": "looked at acmecorp data"}, {"n": 2})
    log_carry.send(CFG)
    assert [d["n"] for d in _desk_lines(laptop, "worklog")] == [2]
    assert log_carry.held()[0]["why"].startswith("has a word from hold-words.txt")


def test_a_named_file_that_is_a_link_elsewhere_is_refused(laptop, tmp_path):
    other = tmp_path / "secret.txt"
    other.write_text('{"x": 1}\n')
    (laptop["home"] / ".claude" / "worklog" / "worklog.jsonl").symlink_to(other)
    with pytest.raises(log_carry.CarryError, match="not a plain file"):
        log_carry.send(CFG)
    assert not laptop["desk"].exists()


def test_it_reads_only_the_three_named_places(laptop):
    src = log_carry.sources()
    assert set(src) == {"telemetry", "worklog", "questions"}
    assert src["worklog"] == laptop["home"] / ".claude" / "worklog" / "worklog.jsonl"
    assert src["questions"] == laptop["home"] / ".claude" / "worklog" / "questions.jsonl"
    assert src["telemetry"] == laptop["cfg"] / "claude-telemetry"


def test_without_the_gripe_door_it_says_so(laptop):  # noqa: ARG001
    with pytest.raises(log_carry.CarryError, match="no gripe door"):
        log_carry.send({"mode": "local"})


@pytest.mark.parametrize(
    "doc",
    [
        {"note": "line one\n555-123-4567"},
        {"note": "call (555)123-4567"},
        {"ssn": "123-45-6789"},
        {"note": "account 1234567890."},
        {"note": "card 4111111111111111."},
        {"note": "card 4111-1111-1111-1111."},
        {"note": "call 5551234567."},
        {"note": "acct-1234567890"},
        {"note": "card-4111111111111111"},
        {"note": "ACCT1234567890"},
        {"note": "acct_1234567890"},
        {"note": "call 5551234567- now"},
        {"note": "(555)-123-4567"},
        {"note": "123 45 6789"},
        {"note": "ssn 123456789"},
        {"note": "555 - 123 - 4567"},
        {"note": "555\u00a0123\u00a04567"},
        {"note": "555\u2013123\u20134567"},
        {"note": "555/123/4567"},
        {"note": "1234-56-7890123"},
        {"note": "write to jane@ex\u00e4mple.org"},
        {"note": "datadog key " + "0123456789abcdef" * 2 + "01234567"},
        {"note": "555_123_4567"},
        {"note": "123_45_6789"},
    ],
)
def test_customer_numbers_and_emails_are_caught_through_json_quoting_and_escapes(doc):
    assert log_carry.flag(json.dumps(doc), []) is not None


def test_a_hold_word_is_caught_through_a_json_escape():
    assert log_carry.flag(json.dumps({"n": "Caf\u00e9 notes"}), ["café"]).startswith(
        "has a word from hold-words.txt"
    )


def test_a_plain_worklog_line_is_not_flagged():
    line = json.dumps({"v": 4, "date": "2026-12-28", "goal": "fix the widget", "redirects": 2})
    assert log_carry.flag(line, []) is None


def test_a_line_that_is_not_an_object_is_held_and_cannot_be_released(laptop):
    _worklog(laptop, {"n": 1})
    with (laptop["home"] / ".claude" / "worklog" / "worklog.jsonl").open("a") as f:
        f.write("[1, 2]\n")
    log_carry.send(CFG)
    (h,) = log_carry.held()
    assert h["why"] == "not a JSON object"
    with pytest.raises(log_carry.CarryError, match="cannot go"):
        log_carry.release(h["id"])


def test_a_lone_surrogate_goes_as_an_escape_and_is_filed(laptop):
    with (laptop["home"] / ".claude" / "worklog" / "worklog.jsonl").open("a") as f:
        f.write('{"note": "bad \\ud800 char", "sep": "a\\u2028b"}\n')
    assert log_carry.send(CFG).startswith("sent logs-")
    assert _desk_lines(laptop, "worklog")[0]["sep"] == "a\u2028b"


def test_a_rotated_file_stops_its_sending_until_restart(laptop):
    _worklog(laptop, {"n": 1})
    log_carry.send(CFG)
    path = laptop["home"] / ".claude" / "worklog" / "worklog.jsonl"
    path.write_text(json.dumps({"n": "new file, longer than the old one was"}) + "\n")
    with pytest.raises(log_carry.CarryError, match="restart worklog"):
        log_carry.send(CFG)
    log_carry.restart("worklog")
    log_carry.send(CFG)
    assert len(_desk_lines(laptop, "worklog")) == 2


def test_a_missing_file_keeps_its_place(laptop):
    _worklog(laptop, {"n": 1})
    log_carry.send(CFG)
    path = laptop["home"] / ".claude" / "worklog" / "worklog.jsonl"
    keep = path.read_text()
    path.unlink()
    assert log_carry.send(CFG).startswith("nothing new to send")
    path.write_text(keep + json.dumps({"n": 2}) + "\n")
    log_carry.send(CFG)
    assert sorted(d["n"] for d in _desk_lines(laptop, "worklog")) == [1, 2]


def test_a_refused_batch_can_be_set_aside_and_sending_goes_on(laptop):
    _worklog(laptop, {"n": 1})
    laptop["cmds"][0] = ["sh", "-c", "echo 'refused: no' >&2; exit 1"]
    assert "the desktop refused it (refused: no)" in log_carry.send(CFG)
    assert "refused" in log_carry.send(CFG)  # kept, not lost
    assert log_carry.discard().startswith("set aside logs-")
    assert list((laptop["cfg"] / "log-carry" / "refused").glob("logs-*.tar"))
    assert log_carry.send(CFG).startswith("nothing new to send")


def test_a_stored_answer_for_another_batch_does_not_count(laptop):
    _worklog(laptop, {"n": 1})
    laptop["cmds"][0] = ["sh", "-c", "cat >/dev/null; echo 'stored logs-20260101-000000-00000000'"]
    assert log_carry.send(CFG).startswith("not sent")


def test_a_released_line_in_a_waiting_batch_cannot_be_dropped(laptop):
    _worklog(laptop, {"n": 1, "note": "mail a@b.co"})
    log_carry.send(CFG)
    (h,) = log_carry.held()
    log_carry.release(h["id"])
    laptop["cmds"][0] = ["sh", "-c", "cat >/dev/null; exit 255"]
    log_carry.send(CFG)
    with pytest.raises(log_carry.CarryError, match="waiting for the desktop"):
        log_carry.drop(h["id"])


def test_holding_the_same_line_again_does_not_add_a_copy(laptop, monkeypatch):
    _worklog(laptop, {"n": 1, "note": "mail a@b.co"})

    def broken(*_a):
        raise log_carry.CarryError("x")

    monkeypatch.setattr(log_carry, "_tar", broken)
    for _ in range(2):
        with pytest.raises(log_carry.CarryError):
            log_carry.send(CFG)
    assert len(log_carry.held()) == 1


def test_two_sends_at_once_are_refused(laptop):  # noqa: ARG001 - the made-up laptop
    with log_carry._locked(), pytest.raises(log_carry.CarryError, match="another send"):
        log_carry.send(CFG)


def test_a_too_big_telemetry_day_stays_and_later_days_still_go(laptop, monkeypatch):
    monkeypatch.setattr(log_carry, "MAX_BATCH", 64 * 1024 + 200)
    _telemetry(laptop, _day(3), {"name": "x" * 400, "value": 1})
    _telemetry(laptop, _day(2), {"name": "y", "value": 2})
    out = log_carry.send(CFG)
    assert f"telemetry for {_day(3)} is over the size cap and stays here" in out
    assert [d["value"] for d in _desk_lines(laptop, "claude-telemetry")] == [2]


def test_a_big_worklog_backlog_goes_in_several_sends(laptop, monkeypatch):
    monkeypatch.setattr(log_carry, "MAX_BATCH", 400)
    _worklog(laptop, *({"n": i, "pad": "p" * 20} for i in range(10)))
    assert "more lines wait: send again" in log_carry.send(CFG)
    for _ in range(6):
        log_carry.send(CFG)
    assert sorted(d["n"] for d in _desk_lines(laptop, "worklog")) == list(range(10))


def test_a_date_with_a_time_is_not_a_number_to_hold():
    assert log_carry.flag(json.dumps({"at": "2026-12-28 10:30", "n": 3}), []) is None


def test_a_deeply_nested_line_is_held_not_a_crash(laptop):
    deep = "[" * 3000 + "]" * 3000
    with (laptop["home"] / ".claude" / "worklog" / "worklog.jsonl").open("a") as f:
        f.write('{"d": ' + deep + "}\n")
    log_carry.send(CFG)
    assert log_carry.held()[0]["why"] in ("not a JSON line", "nested too deep")


def test_a_rotated_worklog_holds_up_only_itself(laptop):
    _worklog(laptop, {"n": 1})
    log_carry.send(CFG)
    (laptop["home"] / ".claude" / "worklog" / "worklog.jsonl").write_text(
        json.dumps({"n": "x" * 40}) + "\n"
    )
    _worklog(laptop, {"q": "why"}, name="questions.jsonl")
    out = log_carry.send(CFG)
    assert out.startswith("sent logs-")
    assert "restart worklog" in out
    assert _desk_lines(laptop, "questions") == [{"q": "why"}]


def test_restart_waits_for_a_batch_that_is_still_waiting(laptop):
    _worklog(laptop, {"n": 1})
    laptop["cmds"][0] = ["sh", "-c", "cat >/dev/null; exit 255"]
    log_carry.send(CFG)
    with pytest.raises(log_carry.CarryError, match="send it first"):
        log_carry.restart("worklog")


def test_released_lines_stay_within_the_batch_size(laptop, monkeypatch):
    monkeypatch.setattr(log_carry, "MAX_BATCH", 4 * 300)
    _worklog(laptop, *({"n": i, "mail": f"x{i}@b.co", "pad": "p" * 100} for i in range(4)))
    log_carry.send(CFG)
    for h in log_carry.held():
        log_carry.release(h["id"])
    for _ in range(4):
        log_carry.send(CFG)
    assert sorted(d["n"] for d in _desk_lines(laptop, "worklog")) == [0, 1, 2, 3]
    assert log_carry.held() == []


def test_ids_hashes_and_times_in_a_worklog_line_are_not_held():
    line = json.dumps(
        {
            "session": "1c38783f-5461-5c12-910d-1818a333f7a0",
            "commit": "f164e5220d4b0ea1ed3fc4ae51181f22fe3b17ee",
            "at": "2026-12-28T22:10:19Z",
            "gripe": "20261228-015457-c827",
            "note": "shipped 5 commits, 12 tests",
        }
    )
    assert log_carry.flag(line, []) is None


def test_a_hold_words_file_with_a_byte_order_mark_still_holds(laptop):
    (laptop["cfg"] / "log-carry").mkdir()
    (laptop["cfg"] / "log-carry" / "hold-words.txt").write_bytes("\ufeffAcmeCorp\n".encode())
    _worklog(laptop, {"note": "acmecorp work"})
    log_carry.send(CFG)
    assert log_carry.held()[0]["why"].startswith("has a word from hold-words.txt")


def test_an_unreadable_hold_words_file_sends_nothing(laptop):
    (laptop["cfg"] / "log-carry" / "hold-words.txt").mkdir(parents=True)  # a folder: unreadable
    _worklog(laptop, {"n": 1})
    with pytest.raises(log_carry.CarryError, match=r"hold-words\.txt cannot be read"):
        log_carry.send(CFG)
    assert not laptop["desk"].exists()


def test_a_damaged_state_file_sends_nothing_rather_than_everything_again(laptop):
    _worklog(laptop, {"n": 1})
    log_carry.send(CFG)
    (laptop["cfg"] / "log-carry" / "state.json").write_text("{half")
    _worklog(laptop, {"n": 2})
    with pytest.raises(log_carry.CarryError, match="cannot be read"):
        log_carry.send(CFG)
    assert len(_desk_lines(laptop, "worklog")) == 1


def test_only_a_refused_batch_can_be_discarded(laptop):
    _worklog(laptop, {"n": 1})
    laptop["cmds"][0] = ["sh", "-c", "cat >/dev/null; exit 255"]
    log_carry.send(CFG)
    with pytest.raises(log_carry.CarryError, match="only unanswered"):
        log_carry.discard()


def test_a_linked_worklog_folder_is_refused(laptop, tmp_path):
    real = tmp_path / "elsewhere"
    real.mkdir()
    (real / "worklog.jsonl").write_text('{"n": 1}\n')
    wl = laptop["home"] / ".claude" / "worklog"
    wl.rmdir()
    wl.symlink_to(real)
    with pytest.raises(log_carry.CarryError, match="plain folder"):
        log_carry.send(CFG)


def test_held_lines_are_readable_by_this_user_only(laptop):
    _worklog(laptop, {"note": "mail a@b.co"})
    log_carry.send(CFG)
    folder = laptop["cfg"] / "log-carry"
    assert folder.stat().st_mode & 0o777 == 0o700
    for f in (folder / "held").iterdir():
        assert f.stat().st_mode & 0o777 == 0o600


def test_a_linked_telemetry_folder_holds_up_only_telemetry(laptop, tmp_path):
    real = tmp_path / "tele"
    real.mkdir()
    tele = laptop["cfg"] / "claude-telemetry"
    tele.rmdir()
    tele.symlink_to(real)
    _worklog(laptop, {"n": 1})
    out = log_carry.send(CFG)
    assert "telemetry stays here" in out
    assert [d["n"] for d in _desk_lines(laptop, "worklog")] == [1]


def test_at_most_400_telemetry_days_go_in_one_batch(laptop):
    for i in range(2, 405):
        _telemetry(laptop, _day(i), {"v": i})
    log_carry.send(CFG)
    assert len(list((laptop["desk"] / "claude-telemetry").glob("*.jsonl"))) == 400
    log_carry.send(CFG)
    assert len(list((laptop["desk"] / "claude-telemetry").glob("*.jsonl"))) == 403


def test_the_logs_land_beside_the_inbox_not_in_it(laptop):
    _worklog(laptop, {"n": 1})
    log_carry.send(CFG)
    assert laptop["desk"].parent.name == "lb-logs"
    inbox_root = laptop["desk"].parent.parent / "lb-inbox"
    assert not (inbox_root / "logs").exists()
    assert laptop["desk"].parent.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize(
    "text", ["a clean pass", "one pass over the logs", "tests passed", "the author", "authority"]
)
def test_ordinary_words_that_look_like_secret_words_are_not_held(text):
    assert log_carry.flag(json.dumps({"note": text}), []) is None


def test_hold_words_match_whatever_the_unicode_form_or_spacing(laptop):
    (laptop["cfg"] / "log-carry").mkdir()
    (laptop["cfg"] / "log-carry" / "hold-words.txt").write_text("Caf\u00e9 Corp\n")
    _worklog(laptop, {"note": "met Cafe\u0301  corp today"})
    log_carry.send(CFG)
    assert log_carry.held()[0]["why"].startswith("has a word from hold-words.txt")


def test_telemetry_records_that_cannot_go_are_counted(laptop):
    path = laptop["cfg"] / "claude-telemetry" / f"{_day(2)}.jsonl"
    path.write_text('{"v": 1}\nnot json\n[1]\n')
    out = log_carry.send(CFG)
    assert f"2 telemetry record(s) of {_day(2)} could not go" in out


def test_a_day_the_desktop_already_had_is_named_in_the_result(laptop):
    _telemetry(laptop, _day(2), {"v": 1})
    log_carry.send(CFG)
    st = json.loads((laptop["cfg"] / "log-carry" / "state.json").read_text())
    st["days"] = []  # as if the laptop forgot it sent that day
    (laptop["cfg"] / "log-carry" / "state.json").write_text(json.dumps(st))
    assert f"desktop kept: {_day(2)} was filed before" in log_carry.send(CFG)


def test_a_machine_with_no_telemetry_folder_still_sends_and_says_so(laptop):
    # A machine whose Claude telemetry goes somewhere else has no folder here: it carries
    # no telemetry, changes nothing about it, and still sends the worklog and questions.
    (laptop["cfg"] / "claude-telemetry").rmdir()
    _worklog(laptop, {"n": 1})
    _worklog(laptop, {"q": "why"}, name="questions.jsonl")
    out = log_carry.send(CFG)
    assert out.startswith("sent logs-")
    assert "no Claude telemetry kept here" in out
    assert [d["n"] for d in _desk_lines(laptop, "worklog")] == [1]
    assert _desk_lines(laptop, "questions") == [{"q": "why"}]
    assert not (laptop["cfg"] / "claude-telemetry").exists()  # nothing made for it
    assert log_carry.send(CFG).startswith(
        "nothing new to send; no Claude telemetry kept here (its settings are left as they are)"
    )


def test_missing_worklog_and_question_files_are_not_an_error(laptop):
    _telemetry(laptop, _day(2), {"v": 1})
    assert log_carry.send(CFG).startswith("sent logs-")
    assert _desk_lines(laptop, "claude-telemetry") == [{"v": 1}]


# -- QUA-313: the pinned scanner decides what is a secret ---------------------------------------

_A = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"


def _rand(n, chars=_A, seed=0):
    import random

    rng = random.Random(seed)  # noqa: S311 (made-up test values, the same every run)
    return "".join(rng.choice(chars) for _ in range(n))


def _key_shapes():
    return [
        "new key gh" + "p_" + _rand(36, seed=1),
        "slack xox"
        + "b-"
        + _rand(12, "0123456789", 3)
        + "-"
        + _rand(13, "0123456789", 4)
        + "-"
        + _rand(24, seed=5),
        "-----BEGIN "
        + "OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ"
        + "\n-----END OPENSSH PRIVATE KEY-----",
        "cloned https://bob:" + PW + "@git.example.test/repo.git",
    ]


CLEANUP_NOTES = [
    "revoked 4 stale personal access tokens and rotated the service principal secret",
    "audited secret scopes on the workspace; removed write from 2 scopes",
    "token cleanup: listed tokens older than 90 days, revoked the unused ones",
    "moved the API key into the secret scope and dropped it from the config",
    "Secrets: removed the hard-coded credentials from the notebook",
    "password reset flow fixed for the test user",
]


@needs_scanner
@pytest.mark.parametrize("text", _key_shapes())
def test_the_real_scanner_holds_key_shapes(text):
    (hit,) = _real_secrets([json.dumps({"goal": text})]).values()
    assert str(hit).startswith("looks like a secret (the secret check): the scanner's ")


def _real_secrets(lines):
    saved = log_carry._scan
    log_carry._scan = REAL_SCAN
    try:
        return log_carry._secrets(lines)
    finally:
        log_carry._scan = saved


@needs_scanner
def test_the_real_scanner_lets_cleanup_notes_go_and_sees_through_escapes_and_allow():
    notes = [json.dumps({"goal": t}) for t in CLEANUP_NOTES]
    assert _real_secrets(notes) == {}
    key = "gh" + "p_" + _rand(36, seed=9)
    escaped = json.dumps({"goal": "new key " + key}).replace("p_", "\\u0070_")
    allowed = json.dumps({"goal": "new key " + key + "  # betterleaks" + ":allow"})
    hits = _real_secrets([escaped, allowed])
    assert set(hits) == {0, 1}
    assert hits[0].value == key  # what matched, exactly, for masking


@needs_scanner
def test_held_masks_what_the_real_scanner_found():
    key = "gh" + "p_" + _rand(36, seed=11)
    saved = log_carry._scan
    log_carry._scan = REAL_SCAN
    try:
        ((_, shown),) = log_carry.previews([{"line": json.dumps({"goal": "key " + key})}], [])
    finally:
        log_carry._scan = saved
    assert key[3:] not in shown
    assert "ghp..." in shown


@pytest.mark.parametrize(
    "broken",
    ["no bwrap", "no scanner", "wrong build", "no pin", "fails", "bad report"],
)
def test_without_a_working_secret_check_nothing_is_sent(laptop, monkeypatch, tmp_path, broken):
    monkeypatch.setattr(log_carry, "_scan", REAL_SCAN)
    _worklog(laptop, {"n": 1, "goal": "plain"})
    fake = tmp_path / "bin" / "betterleaks"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    real_which = log_carry.shutil.which

    def which(name):
        if name == "bwrap":
            return None if broken == "no bwrap" else real_which("bwrap") or "/usr/bin/bwrap"
        return None if broken == "no scanner" else str(fake)

    monkeypatch.setattr(log_carry.shutil, "which", which)
    digest = __import__("hashlib").sha256(fake.read_bytes()).hexdigest()
    if broken == "no pin":
        monkeypatch.setattr(
            log_carry,
            "_pinned",
            lambda: (_ for _ in ()).throw(
                log_carry.ScanError("the secret check cannot run (no pinned scanner)")
            ),
        )
    else:
        monkeypatch.setattr(
            log_carry, "_pinned", lambda: "0" * 64 if broken == "wrong build" else digest
        )

    class Run:
        def __init__(self, code, out):
            self.returncode, self.stdout = code, out

    runs = {"fails": Run(2, b""), "bad report": Run(0, b"not json")}
    monkeypatch.setattr(
        log_carry.subprocess, "run", lambda *_a, **_k: runs.get(broken, Run(3, b"[]"))
    )
    with pytest.raises(log_carry.ScanError, match="secret check"):
        log_carry.send(CFG)
    assert not (laptop["desk"] / "worklog").exists()
    assert log_carry.load_state()["offsets"] == {}


def test_held_lines_stay_held_until_released_one_by_one(laptop):
    _worklog(laptop, {"n": 1, "note": "key " + FAKE_SECRET}, {"n": 2})
    log_carry.send(CFG)
    (still,) = log_carry.held()
    folder = laptop["cfg"] / "log-carry" / "held"
    old = {"kind": "worklog", "why": "looks like a secret (a key, token or password)"}
    line = json.dumps({"n": 3, "note": "revoked the old secret scopes"})
    (folder / "0000aaaa.json").write_text(json.dumps({**old, "line": line, "releasable": True}))
    _worklog(laptop, {"n": 4})
    said = log_carry.send(CFG)
    assert "pass" not in said.split(";", 1)[1]
    assert sorted(d["n"] for d in _desk_lines(laptop, "worklog")) == [2, 4]  # 3 waits
    assert {h["id"] for h in log_carry.held()} == {still["id"], "0000aaaa"}
    assert log_carry.held()[0]["why"] == old["why"] or log_carry.held()[1]["why"] == old["why"]
    log_carry.release("0000aaaa")
    log_carry.send(CFG)
    assert sorted(d["n"] for d in _desk_lines(laptop, "worklog")) == [2, 3, 4]
    log_carry.drop(still["id"])
    assert log_carry.held() == []


def test_held_shows_every_match_masked_and_nothing_when_the_check_cannot_run(
    laptop, monkeypatch, capsys
):
    mail = "jane" + "@example.org"
    _worklog(laptop, {"n": 1, "note": f"key {FAKE_SECRET}x and later"}, {"n": 2, "to": mail})
    log_carry.send(CFG)
    assert log_carry.main(["held"]) == 0
    out = capsys.readouterr().out
    assert FAKE_SECRET[3:] not in out
    assert mail not in out
    assert "and later" in out
    assert "FAK..." in out

    def broken(_texts):
        raise log_carry.ScanError("the secret check cannot run (betterleaks is not installed)")

    monkeypatch.setattr(log_carry, "_scan", broken)
    assert log_carry.main(["held"]) == 0
    out = capsys.readouterr().out
    assert "and later" not in out
    assert "(not shown: the secret check cannot run" in out


def test_a_field_name_that_is_the_match_is_not_shown_in_the_reason(monkeypatch):
    monkeypatch.setattr(log_carry, "_scan", _fake_scan)
    mail = "jane" + "@corp.example"
    why = log_carry.flag(json.dumps({mail: 1}), [])
    assert why is not None
    assert mail[4:] not in why
    hits = log_carry._secrets([json.dumps({FAKE_SECRET: 1})])
    assert FAKE_SECRET[4:] not in str(hits[0])


def test_a_skill_name_the_scanner_holds_goes_as_held_skill(laptop):  # noqa: ARG001
    body = (json.dumps({"kind": "skill", "skill": FAKE_SECRET}) + "\n").encode()
    body += (json.dumps({"kind": "skill", "skill": "plain-skill"}) + "\n").encode()
    out = [json.loads(x)["skill"] for x in log_carry._recheck_skills(body, ["x"]).splitlines()]
    assert out == ["held_skill", "plain-skill"]


def test_the_send_line_says_the_usage_numbers(laptop):
    _worklog(laptop, {"n": 1})
    assert "usage numbers: none new" in log_carry.send(CFG)


class _Run:
    def __init__(self, code, out):
        self.returncode, self.stdout = code, out


def _found_last(data, code=3):
    """A stand-in scanner run that finds only the last line (the made-up key)."""
    lines = data.decode().split("\n")[:-1]
    last = lines[-1]
    hit = {
        "StartLine": len(lines),
        "StartColumn": 1,
        "EndColumn": len(last),
        "RuleID": "github-pat",
    }
    return _Run(code, json.dumps([hit]).encode())


@pytest.mark.parametrize(
    ("run", "why"),
    [
        (lambda _data: _Run(0, b""), "exit 0"),
        (lambda _data: _Run(0, b"[]"), "exit 0"),
        (lambda _data: _Run(3, b"[]"), "did not read to the end"),
        (lambda data: _found_last(data[: len(data) // 2] + b"\n"), "did not read to the end"),
    ],
)
def test_a_scan_that_did_not_find_the_made_up_key_counts_as_failed(monkeypatch, run, why):
    monkeypatch.setattr(log_carry, "_scanner", lambda: "/bin/true")
    monkeypatch.setattr(log_carry.subprocess, "run", lambda _cmd, **kw: run(kw["input"]))
    with pytest.raises(log_carry.ScanError, match=why):
        REAL_SCAN(["one line", "and " + "another"])


@needs_scanner
def test_the_real_scanner_finds_the_made_up_key_every_time():
    for _ in range(10):
        assert REAL_SCAN(["plain"]) == {}


def test_an_unreadable_scanner_stops_the_send_cleanly(laptop, monkeypatch, tmp_path):
    monkeypatch.setattr(log_carry, "_scan", REAL_SCAN)
    _worklog(laptop, {"n": 1})
    fake = tmp_path / "betterleaks"
    fake.write_text("x")
    fake.chmod(0)
    monkeypatch.setattr(
        log_carry.shutil,
        "which",
        lambda name: str(fake) if name == "betterleaks" else "/usr/bin/bwrap",
    )
    monkeypatch.setattr(log_carry, "_pinned", lambda: "0" * 64)
    with pytest.raises(log_carry.ScanError, match="cannot be read"):
        log_carry.send(CFG)
    assert log_carry.main(["send"]) == 1
    assert not (laptop["desk"] / "worklog").exists()


def test_a_lone_surrogate_reaches_the_scanner_without_a_crash(monkeypatch):
    seen = {}

    def run(_cmd, **kw):
        seen["input"] = kw["input"]
        return _found_last(kw["input"])

    monkeypatch.setattr(log_carry, "_scanner", lambda: "/bin/true")
    monkeypatch.setattr(log_carry.subprocess, "run", run)
    assert REAL_SCAN(["cut \ud83d here"]) == {}
    assert seen["input"].startswith(b"cut ? here\n")
    assert log_carry.mask("\ud83dabcdefg").isascii()


def test_a_line_with_a_lone_surrogate_is_sent_or_held_never_a_crash(laptop):
    with (laptop["home"] / ".claude" / "worklog" / "worklog.jsonl").open("a") as f:
        f.write('{"n": 1, "note": "cut \\ud83d"}\n')
        f.write('{"n": 2, "note": "cut \\ud83d ' + FAKE_SECRET + '"}\n')
    assert log_carry.send(CFG).startswith("sent logs-")
    assert [d["n"] for d in _desk_lines(laptop, "worklog")] == [1]
    ((_, shown),) = log_carry.previews(log_carry.held(), [])
    assert FAKE_SECRET[3:] not in shown


@needs_scanner
def test_held_masks_every_key_in_a_line_not_only_the_first(monkeypatch):
    monkeypatch.setattr(log_carry, "_scan", REAL_SCAN)
    one = "gh" + "p_" + _rand(36, seed=21)
    two = "gh" + "p_" + _rand(36, seed=22)
    ((_, shown),) = log_carry.previews([{"line": json.dumps({"goal": f"old {one} new {two}"})}], [])
    assert one[3:] not in shown
    assert two[3:] not in shown


def test_nothing_new_is_no_failure_and_runs_no_scanner(laptop, monkeypatch):
    def no_scanner(_texts):
        raise AssertionError("scanned with nothing to check")

    monkeypatch.setattr(log_carry, "_scan", no_scanner)
    folder = laptop["cfg"] / "log-carry" / "held"
    folder.mkdir(parents=True)
    line = json.dumps({"n": 3, "note": "revoked the old secret scopes"})
    doc = {"kind": "worklog", "why": "looks like a secret", "line": line, "releasable": True}
    (folder / "0000aaaa.json").write_text(json.dumps(doc))
    assert log_carry.send(CFG).startswith("nothing new to send")


def test_a_match_across_lines_holds_every_line_it_touches_and_shows_none(monkeypatch):
    def run(_cmd, **kw):
        lines = kw["input"].decode().split("\n")[:-1]
        span = {
            "StartLine": 1,
            "EndLine": 5,
            "StartColumn": 5,
            "EndColumn": 4,
            "RuleID": "private-key",
        }
        end = {"StartLine": len(lines), "EndLine": len(lines), "StartColumn": 1}
        end |= {"EndColumn": len(lines[-1]), "RuleID": "github-pat"}
        return _Run(3, json.dumps([span, end]).encode())

    monkeypatch.setattr(log_carry, "_scanner", lambda: "/bin/true")
    monkeypatch.setattr(log_carry.subprocess, "run", run)
    monkeypatch.setattr(log_carry, "_scan", REAL_SCAN)
    lines = ["first part", "second part", "third part", "fourth"]
    found = log_carry._secrets(lines)
    assert set(found) == {0, 1, 2}  # scan lines 1-5: each line's string, then the line
    shown = log_carry.previews([{"line": x} for x in lines[:3]], [])
    assert all(text == "(not shown: a match in it runs across lines)" for _, text in shown)


def test_held_cuts_a_long_line_and_says_so_and_held_id_shows_it_all(laptop, capsys):
    _worklog(laptop, {"n": 1, "note": "x" * 400 + " key " + FAKE_SECRET + " end"})
    log_carry.send(CFG)
    (h,) = log_carry.held()
    assert log_carry.main(["held"]) == 0
    out = capsys.readouterr().out
    assert f"characters: lb-logs-send held {h['id']}]" in out
    assert log_carry.main(["held", h["id"]]) == 0
    out = capsys.readouterr().out
    assert "FAK..." in out
    assert " end" in out
    assert FAKE_SECRET[3:] not in out


@needs_scanner
@pytest.mark.parametrize(
    ("doc", "held"),
    [
        ({"password": "Xq7" + "Lm2Rv9sKw4Tz"}, True),
        ({"cfg": '"password": "' + "Xq7" + 'Lm2Rv9sKw4Tz"'}, True),
        ({"env": "password=" + PW}, True),
        ({"env": "API_KEY=" + "Xq7Lm2Rv9" + "sKw4TzAb12"}, True),
        ({"cmd": "curl -u bob:" + "Xq7Lm2Rv9" + "sKw4Tz https://example.test"}, True),
        (
            {
                "h": "Authorization: Bearer "
                + ".".join(
                    [
                        "ey" + "JhbGciOiJIUzI1NiJ9",
                        "ey" + "JzdWIiOiIxMjM0NTY3ODkwIn0",
                        "SflKxwRJSMeKKF2QT4fw" + "pMeJf36POk6yJV_adQssw5c",
                    ]
                )
            },
            True,
        ),
        # Known limits, in the docs: what the scanner lets through.
        ({"env": "DB_PASS=" + "Xq7Lm2Rv9" + "sKw4Tz"}, False),
        ({"h": "Authorization: Bearer " + "Xq7Lm2Rv9" + "sKw4TzAb12Cd34"}, False),
        ({"n": "the password is " + "Xq7Lm2Rv9" + "sKw4Tz"}, False),
        ({"cmd": "login --password " + "Xq7Lm2Rv9" + "sKw4Tz"}, False),
        ({"cmd": "mysql -p" + "Xq7Lm2Rv9" + "sKw4Tz db"}, False),
        ({"cmd": "sshpass -p " + "Xq7Lm2Rv9" + "sKw4Tz ssh host"}, False),
        ({"h": "Authorization: Basic " + "Ym9iOlhxN0xtMlJ2" + "OXNLdzRUeg=="}, False),
        ({"password": {"value": "Xq7Lm2Rv9" + "sKw4Tz"}}, False),
        # and what it does hold of the older shapes
        ({"cmd": "curl --user bob:" + "Xq7Lm2Rv9" + "sKw4Tz https://example.test"}, True),
        ({"db": "redis://:" + "Xq7Lm2Rv9" + "sKw4Tz@host:6379"}, True),
        ({"auth": "Xq7Lm2Rv9" + "sKw4Tz"}, True),
    ],
)
def test_what_the_real_scanner_holds_and_lets_through(doc, held):
    assert (0 in _real_secrets([json.dumps(doc)])) is held
