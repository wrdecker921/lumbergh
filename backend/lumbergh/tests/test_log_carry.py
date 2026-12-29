"""Carrying a laptop's logs to the desktop (QUA-313): the sender against the real receiver.

The laptop side is made up: a temporary home and config folder stand in for the laptop, and
the "ssh" command is the receiver itself run with --from, as the forced command would."""

import json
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


@pytest.fixture
def laptop(tmp_path, monkeypatch):
    home = tmp_path / "home"
    cfg = tmp_path / "config"
    inbox = tmp_path / "desk" / "lb-inbox" / "gripes"
    (home / ".claude" / "worklog").mkdir(parents=True)
    (cfg / "claude-telemetry").mkdir(parents=True)
    monkeypatch.setattr(log_carry, "CONFIG_DIR", cfg)
    monkeypatch.setattr(log_carry, "_home", lambda: home)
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
        {"n": 2, "note": "token = abcdefghijkl"},
        {"n": 3, "note": "ask jane.doe@example.org"},
        {"n": 4, "note": "call 555-123-4567"},
    )
    assert log_carry.send(CFG).endswith("; 3 line(s) held back here (see: held)")
    assert [d["n"] for d in _desk_lines(laptop, "worklog")] == [1]
    held = log_carry.held()
    assert [h["why"] for h in held] == sorted(
        [
            "looks like a secret (a key, token or password)",
            "has an email address",
            "has a phone, card, account or social security number",
        ],
        key=[h["why"] for h in held].index,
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
    assert log_carry.held()[0]["why"] == "has a word from hold-words.txt"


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
        {"note": "set", "password": f"{PW}"},
        {"cfg": '"api_key": "abcdef123456"'},
        {"note": "line one\n555-123-4567"},
        {"note": "call (555)123-4567"},
        {"env": "AWS_SECRET_ACCESS_KEY=abcdefghijklmnop"},
        {"h": "Authorization: Bearer abcdefghijklmnop"},
        {"k": "sk-proj-abcdefghijklmnopqrstu"},
        {"k": "dapi0123456789abcdef0123"},
        {"k": "AIzaSyA1234567890abcdefghijklmnopqrstu"},
        {"k": "glpat-abcdefghijklmnop"},
        {"ssn": "123-45-6789"},
        {"note": "account 1234567890."},
        {"note": "card 4111111111111111."},
        {"note": "card 4111-1111-1111-1111."},
        {"note": "call 5551234567."},
        {"env": "SECRET_KEY=abcdef1234567"},
        {"env": "DJANGO_SECRET_KEY=abcdef1234567"},
        {"env": "PRIVATE_KEY=abcdef1234567"},
        {"k": "sk" + "_live_" + "abcdefghijklmnop"},
        {"db": f"postgres://bob:{PW}@localhost/db"},
        {"password": {"value": f"{PW}"}},
        {"note": "acct-1234567890"},
        {"note": "card-4111111111111111"},
        {"note": "ACCT1234567890"},
        {"note": "acct_1234567890"},
        {"note": "call 5551234567- now"},
        {"note": "(555)-123-4567"},
        {"note": "123 45 6789"},
        {"note": "ssn 123456789"},
        {"k": "sk-svcacct-AbCdEf0123456789xyz"},
        {"k": "sk-or-v1-0123456789abcdef0123"},
        {"k": "hf_AbCdEf0123456789xyzAB"},
        {"k": "npm_AbCdEf0123456789xyzAB"},
        {"k": "xa" + "pp-1-A0123-0123-abcdef"},
        {"k": "ASIAABCDEFGHIJKLMNOP"},
        {"u": "https://hooks.slack.com/services/T000/B000/XXXX"},
        {"cmd": f"login --password {PW}"},
        {"note": f"the password is {PW}"},
        {"env": f"pwd={PW}x"},
        {"env": "passphrase=correct horse"},
        {"h": "Authorization: Basic dXNlcjpwYXNz"},
        {"db": f"redis://:{PW}@host:6379"},
        {"blob": "Zx9QwErTy7UiOp3AsDfGh2JkL"},
        {"cmd": f"NPM_TOKEN={PW}"},
        {"cmd": "SLACK_TOKEN=abcdefghijklmnop"},
        {"note": f"auth_token: {PW}"},
        {"note": "555 - 123 - 4567"},
        {"note": "555\u00a0123\u00a04567"},
        {"note": "555\u2013123\u20134567"},
        {"note": "555/123/4567"},
        {"note": "1234-56-7890123"},
        {"k": "datadog key 0123456789abcdef0123456789abcdef"},
        {"h": f"authorization: bearer {PW}x"},
        {"cmd": "curl -u " + LOGIN + " https://example.test"},
        {"cmd": f"mysql -p{PW} db"},
        {"note": "write to jane@ex\u00e4mple.org"},
        {"env": f"DB_PASS={PW}"},
        {"env": f"SMTP_PASS={PW}"},
        {"note": f"pass: {PW}"},
        {"cmd": f"deploy --token {PW}abc"},
        {"note": f"token {PW}abc"},
        {"cmd": "curl --user " + LOGIN + " https://example.test"},
        {"cmd": f"sshpass -p {PW} ssh host"},
        {"auth": f"{PW}"},
        {"note": f"pw: {PW}"},
        {"note": "datadog app key " + "a1" * 20},
        {"cmd": 'curl -H f"Authorization: {PW}abc"'},
        {"authorization": f"{PW}abc"},
        {"h": "Authorization: " + "ab12" * 10},
        {"note": f"my key is {PW}abc"},
        {"note": "datadog key " + "0123456789abcdef" * 2 + "01234567"},
        {"note": "555_123_4567"},
        {"note": "123_45_6789"},
    ],
)
def test_secrets_and_numbers_are_caught_through_json_quoting_and_escapes(doc):
    assert log_carry.flag(json.dumps(doc), []) is not None


def test_a_hold_word_is_caught_through_a_json_escape():
    assert (
        log_carry.flag(json.dumps({"n": "Caf\u00e9 notes"}), ["café"])
        == "has a word from hold-words.txt"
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
    assert log_carry.held()[0]["why"] == "has a word from hold-words.txt"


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
    assert log_carry.held()[0]["why"] == "has a word from hold-words.txt"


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
