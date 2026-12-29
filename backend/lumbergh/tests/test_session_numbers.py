"""Numbers from Claude's session files (session_numbers.py): only the allowed fields leave.

Everything here is made up: a temporary home with session files shaped like Claude Code's."""

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from lumbergh import log_carry, session_numbers

# Words that must never appear in what is written: prompt and reply text, tool input and
# output, paths, folder, repo, branch and machine names. All made up.
FORBIDDEN = [
    "PROMPT-TEXT-zebra",
    "REPLY-TEXT-quokka",
    "/home/someone/projects/acme-repo",
    "acme-repo",
    "feature/acme-branch",
    "ls -la /etc",
    "TOOL-OUTPUT-okapi",
    "acmeserver",
    "desk-machine-7",
    "acme-gateway-model",
    "AcmeInternalTool",
]
SID = "11111111-2222-3333-4444-555555555555"
SID2 = "66666666-7777-8888-9999-000000000000"
DAY = (datetime.now(UTC) - timedelta(days=2)).replace(hour=12, minute=0, second=0, microsecond=0)


def _rid(n):
    return f"req_{n:012d}AbCd"


def _tid(n):
    return f"toolu_{n:012d}XyZ"


def _ts(minutes: int, day=None) -> str:
    return ((day or DAY) + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def _assistant(rid, minutes, usage, content, model="claude-opus-5-5", sid=SID, day=None):
    return {
        "type": "assistant",
        "sessionId": sid,
        "requestId": rid,
        "timestamp": _ts(minutes, day),
        "cwd": "/home/someone/projects/acme-repo",
        "gitBranch": "feature/acme-branch",
        "hostname": "desk-machine-7",
        "message": {"model": model, "usage": usage, "content": content},
    }


USAGE = {
    "input_tokens": 10,
    "output_tokens": 1000,
    "cache_read_input_tokens": 100_000,
    "cache_creation_input_tokens": 3000,
    "cache_creation": {"ephemeral_5m_input_tokens": 1000, "ephemeral_1h_input_tokens": 2000},
    "speed": "standard",
}


def _session_lines():
    return [
        {
            "type": "user",
            "sessionId": SID,
            "timestamp": _ts(0),
            "message": {"content": "PROMPT-TEXT-zebra"},
        },
        # One request written as two lines (streaming): the one with the most output is final.
        _assistant(
            _rid(1),
            1,
            {**USAGE, "output_tokens": 5},
            [{"type": "text", "text": "REPLY-TEXT-quokka"}],
        ),
        _assistant(
            _rid(1),
            2,
            USAGE,
            [
                {
                    "type": "tool_use",
                    "id": _tid(1),
                    "name": "Bash",
                    "input": {"command": "ls -la /etc"},
                },
                {
                    "type": "tool_use",
                    "id": _tid(2),
                    "name": "mcp__acmeserver__query",
                    "input": {"q": "x"},
                },
                {"type": "tool_use", "id": _tid(5), "name": "AcmeInternalTool", "input": {}},
            ],
        ),
        {
            "type": "user",
            "sessionId": SID,
            "timestamp": _ts(3),
            "message": {"content": [{"type": "tool_result", "content": "TOOL-OUTPUT-okapi"}]},
        },
        _assistant(
            _rid(2),
            4,
            USAGE,
            [
                {
                    "type": "tool_use",
                    "id": _tid(3),
                    "name": "Skill",
                    "input": {"skill": "flow:worklog"},
                },
                {
                    "type": "tool_use",
                    "id": _tid(4),
                    "name": "Skill",
                    "input": {"skill": "acme_corp-helper"},
                },
            ],
        ),
        _assistant(_rid(3), 5, USAGE, [], model="acme-gateway-model"),
    ]


def _write_session(folder: Path, name: str, lines: list) -> Path:
    f = folder / name
    f.write_text("".join(json.dumps(x) + "\n" for x in lines))
    return f


@pytest.fixture
def machine(tmp_path, monkeypatch):
    home = tmp_path / "home"
    projects = home / ".claude" / "projects" / "-home-someone-projects-acme-repo"
    projects.mkdir(parents=True)
    lines = _session_lines()
    _write_session(projects, "a.jsonl", lines)
    # A resumed session copies the same history, its usage cut short, into a later file.
    cut = [dict(x, sessionId=SID2) for x in lines]
    cut[2] = dict(cut[2], message=dict(cut[2]["message"], usage={**USAGE, "output_tokens": 7}))
    _write_session(projects, "b-resumed.jsonl", cut)
    cfg = tmp_path / "config"
    monkeypatch.setattr(session_numbers, "source", lambda: home / ".claude" / "projects")
    monkeypatch.setattr(session_numbers, "CONFIG_DIR", cfg)
    monkeypatch.setattr(log_carry, "_scan", lambda _texts: {})  # no scanner needed here
    monkeypatch.setattr(log_carry, "CONFIG_DIR", cfg)
    (cfg / "log-carry").mkdir(parents=True)
    (cfg / "log-carry" / "hold-words.txt").write_text("acme corp\n")
    return {"home": home, "cfg": cfg, "projects": projects}


def _written(machine, day=None):
    day = (day or DAY).date().isoformat()
    text = (machine["cfg"] / "session-numbers" / f"{day}.jsonl").read_text()
    return text, [json.loads(x) for x in text.splitlines()]


def test_only_numbers_and_names_leave_a_session_file(machine):
    session_numbers.run()
    text, lines = _written(machine)
    for word in FORBIDDEN:
        assert word not in text
    allowed = {
        "request": {
            "kind",
            "session.id",
            "request.id",
            "model",
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_5m_tokens",
            "cache_write_1h_tokens",
            "cost_usd",
            "cost",
            "at",
            "source",
        },
        "tool": {"kind", "session.id", "request.id", "tool_use.id", "tool", "at", "source"},
        "skill": {"kind", "session.id", "tool_use.id", "skill", "at", "source"},
    }
    for x in lines:
        assert set(x) == allowed[x["kind"]]
        assert x["source"] == "session-files"


def test_requests_and_tool_uses_count_once_with_the_final_usage(machine):
    session_numbers.run()
    _, lines = _written(machine)
    reqs = {x["request.id"]: x for x in lines if x["kind"] == "request"}
    assert sorted(reqs) == [_rid(1), _rid(2), _rid(3)]  # not doubled by the resumed copy
    r1 = reqs[_rid(1)]
    assert (r1["input_tokens"], r1["output_tokens"], r1["cache_read_tokens"]) == (10, 1000, 100_000)
    assert (r1["cache_write_5m_tokens"], r1["cache_write_1h_tokens"]) == (1000, 2000)
    assert r1["session.id"] == SID  # the session that first had it, not the resumed copy
    tools = [x["tool"] for x in lines if x["kind"] == "tool"]
    assert sorted(tools) == ["Bash", "Skill", "Skill", "mcp_tool", "other_tool"]


def test_cost_is_derived_from_the_price_table_and_unknown_never_guessed(machine):
    session_numbers.run()
    _, lines = _written(machine)
    reqs = {x["request.id"]: x for x in lines if x["kind"] == "request"}
    # Opus 5.5: 10*4 + 1000*20 + 100000*0.20 + 1000*5 + 2000*8, per million
    assert reqs[_rid(1)]["cost_usd"] == pytest.approx(0.06104)
    assert reqs[_rid(1)]["cost"] == "derived"
    assert reqs[_rid(3)]["model"] == "other_model"
    assert reqs[_rid(3)]["cost_usd"] is None
    assert reqs[_rid(3)]["cost"] == "unknown"


@pytest.mark.parametrize(
    "usage",
    [
        {**USAGE, "speed": "fast"},
        {**USAGE, "server_tool_use": {"web_search_requests": 2}},
        {k: v for k, v in USAGE.items() if k != "cache_creation"},  # writes without their split
    ],
)
def test_a_cost_these_numbers_cannot_settle_is_unknown(machine, usage):
    _write_session(machine["projects"], "a.jsonl", [_assistant(_rid(9), 1, usage, [])])
    _write_session(machine["projects"], "b-resumed.jsonl", [])
    session_numbers.run()
    _, lines = _written(machine)
    (r,) = [x for x in lines if x["kind"] == "request"]
    assert r["cost"] == "unknown"
    assert r["cost_usd"] is None


def test_a_skill_name_is_kept_only_if_it_passes_the_hold_check(machine):
    session_numbers.run()
    _, lines = _written(machine)
    # "acme_corp-helper" is held by the hold word "acme corp", hyphens and underscores alike.
    assert sorted(x["skill"] for x in lines if x["kind"] == "skill") == [
        "flow:worklog",
        "held_skill",
    ]


def test_a_provider_without_request_ids_still_counts_by_message_id(machine):
    line = _assistant(None, 1, USAGE, [])
    line.pop("requestId")
    line["message"]["id"] = "msg_000000000001AbCd"
    _write_session(machine["projects"], "a.jsonl", [line])
    _write_session(machine["projects"], "b-resumed.jsonl", [])
    session_numbers.run()
    _, lines = _written(machine)
    assert [x["request.id"] for x in lines] == ["msg_000000000001AbCd"]


def test_it_reads_only_claudes_session_folder_and_never_follows_a_link(machine, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "other.jsonl").write_text(json.dumps(_assistant(_rid(8), 6, USAGE, [])) + "\n")
    (machine["projects"] / "linked.jsonl").symlink_to(outside / "other.jsonl")
    (machine["projects"] / "linked-dir").symlink_to(outside)
    session_numbers.run()
    _, lines = _written(machine)
    assert _rid(8) not in {x.get("request.id") for x in lines}
    assert session_numbers.source() == machine["home"] / ".claude" / "projects"


def test_the_session_files_are_left_as_they_were(machine):
    before = {f: f.read_bytes() for f in machine["projects"].iterdir()}
    session_numbers.run()
    assert {f: f.read_bytes() for f in machine["projects"].iterdir()} == before


def test_a_day_never_loses_a_line(machine):
    session_numbers.run()
    first, _ = _written(machine)
    session_numbers.run()
    assert _written(machine)[0] == first  # the same again, not doubled
    for f in machine["projects"].iterdir():
        f.unlink()  # the transcripts are gone
    session_numbers.run()
    assert _written(machine)[0] == first


def test_the_first_day_is_read_from_its_start_not_from_now(machine):
    # A file last changed early on the oldest day in the window still counts.
    oldest = (datetime.now(UTC) - timedelta(days=session_numbers.DAYS)).replace(hour=0, minute=30)
    f = _write_session(
        machine["projects"], "c.jsonl", [_assistant(_rid(7), 0, USAGE, [], day=oldest)]
    )
    os.utime(f, (oldest.timestamp(), oldest.timestamp()))
    session_numbers.run()
    _, lines = _written(machine, oldest)
    assert [x["request.id"] for x in lines] == [_rid(7)]


def test_after_a_long_gap_it_reaches_back_to_the_day_after_the_last_built(machine):
    session_numbers.run()
    gap = (datetime.now(UTC) - timedelta(days=30)).date()
    (machine["cfg"] / "session-numbers" / ".built-through").write_text(gap.isoformat())
    day = datetime.combine(gap + timedelta(days=1), datetime.min.time(), UTC) + timedelta(hours=12)
    f = _write_session(machine["projects"], "d.jsonl", [_assistant(_rid(6), 0, USAGE, [], day=day)])
    os.utime(f, (day.timestamp(), day.timestamp()))
    session_numbers.run()
    _, lines = _written(machine, day)
    assert [x["request.id"] for x in lines] == [_rid(6)]


def test_the_price_table_holds_only_models_with_every_price():
    table = session_numbers.prices()
    assert "claude-opus-5-5" in table
    for p in table.values():
        assert set(p) >= {"input", "output", "cache_read", "cache_write_5m", "cache_write_1h"}


def _send(machine, monkeypatch):
    receiver = Path(__file__).resolve().parents[3] / "local" / "lb-gripe-receive"
    inbox = machine["home"].parent / "desk" / "lb-inbox" / "gripes"
    cmds = [[sys.executable, str(receiver), "--inbox", str(inbox), "--from", "laptop-test"]]
    monkeypatch.setattr(log_carry.gripe, "_commands", lambda _cfg: cmds)
    monkeypatch.setattr(log_carry, "_home", lambda: machine["home"])
    desk = inbox.parent.parent / "lb-logs" / "laptop-test"
    return log_carry.send({"mode": "ssh", "targets": ["u@desk"]}), desk


def test_the_log_send_carries_finished_days_into_their_own_folder(machine, monkeypatch):
    out, desk = _send(machine, monkeypatch)
    assert out.startswith("sent logs-")
    text = (desk / "session-numbers" / f"{DAY.date().isoformat()}.jsonl").read_text()
    assert _rid(1) in text
    kinds = [json.loads(ln)["kind"] for ln in text.splitlines()]
    n = {k: kinds.count(k) for k in ("request", "tool", "skill")}
    assert n["request"]
    assert n["tool"]
    assert (
        f"usage numbers: {n['request']} request(s), {n['tool']} tool use(s), "
        f"{n['skill']} skill(s) over 1 day(s)"
    ) in out
    for word in FORBIDDEN:
        assert word not in text
    assert not (desk / "claude-telemetry").exists()  # never mixed with real telemetry
    assert log_carry.send({"mode": "ssh", "targets": ["u@desk"]}).startswith("nothing new to send")


def test_a_linked_numbers_day_holds_up_only_the_numbers(machine, monkeypatch, tmp_path):
    session_numbers.run()
    day = machine["cfg"] / "session-numbers" / f"{DAY.date().isoformat()}.jsonl"
    elsewhere = tmp_path / "x.jsonl"
    elsewhere.write_text(day.read_text())
    day.unlink()
    day.symlink_to(elsewhere)
    monkeypatch.setattr(
        session_numbers, "run", lambda: "session numbers: 0 request(s) over 0 day(s)"
    )
    wl = machine["home"] / ".claude" / "worklog"
    wl.mkdir(parents=True)
    (wl / "worklog.jsonl").write_text('{"n": 1}\n')
    out, desk = _send(machine, monkeypatch)
    assert out.startswith("sent logs-")
    assert f"session numbers for {DAY.date().isoformat()} stay here" in out
    assert (desk / "worklog").is_dir()


def test_claude_codes_own_stand_in_messages_are_not_requests(machine):
    line = _assistant(None, 1, {"input_tokens": 0, "output_tokens": 0}, [], model="<synthetic>")
    line.pop("requestId")
    _write_session(machine["projects"], "a.jsonl", [line, _assistant(_rid(1), 2, USAGE, [])])
    _write_session(machine["projects"], "b-resumed.jsonl", [])
    out = session_numbers.run()
    assert "left out" not in out
    _, lines = _written(machine)
    assert [x["request.id"] for x in lines] == [_rid(1)]


def test_the_session_that_made_a_request_keeps_it_though_its_copy_sorts_first(machine):
    for f in machine["projects"].iterdir():
        f.unlink()
    lines = _session_lines()
    other = "99999999-8888-7777-6666-555555555555"
    # The copy's file sorts first and its lines name another session; the original's file
    # is named after the session its lines name.
    _write_session(machine["projects"], f"{SID}.jsonl", [dict(x, sessionId=other) for x in lines])
    _write_session(machine["projects"], f"{SID2}.jsonl", [dict(x, sessionId=SID2) for x in lines])
    session_numbers.run()
    _, out = _written(machine)
    assert {x["session.id"] for x in out if x["kind"] in ("request", "tool")} == {SID2}


def test_bedrock_and_vertex_ids_count(machine):
    line = _assistant(
        "req_vrtx_000000000001AbCd",
        1,
        USAGE,
        [{"type": "tool_use", "id": "toolu_bdrk_000000000001Xy", "name": "Bash", "input": {}}],
    )
    _write_session(machine["projects"], "a.jsonl", [line])
    _write_session(machine["projects"], "b-resumed.jsonl", [])
    session_numbers.run()
    _, lines = _written(machine)
    assert {x["kind"] for x in lines} == {"request", "tool"}


@pytest.mark.parametrize("model", ["claude-acmecorp-prod", "claude-opus-5-5-acme"])
def test_a_gateway_model_alias_is_other_model(machine, model):
    _write_session(machine["projects"], "a.jsonl", [_assistant(_rid(1), 1, USAGE, [], model=model)])
    _write_session(machine["projects"], "b-resumed.jsonl", [])
    session_numbers.run()
    text, lines = _written(machine)
    assert lines[0]["model"] == "other_model"
    assert "acme" not in text


@pytest.mark.parametrize(
    "usage",
    [
        {**USAGE, "inference_geo": "us"},
        {
            **USAGE,
            "cache_creation": {"ephemeral_5m_input_tokens": 10, "ephemeral_1h_input_tokens": 0},
        },
    ],
)
def test_us_only_inference_and_a_split_that_does_not_add_up_are_unknown(machine, usage):
    _write_session(machine["projects"], "a.jsonl", [_assistant(_rid(1), 1, usage, [])])
    _write_session(machine["projects"], "b-resumed.jsonl", [])
    session_numbers.run()
    _, lines = _written(machine)
    assert lines[0]["cost"] == "unknown"


def test_a_bad_day_never_marks_a_good_day_before_it_as_carried(machine, monkeypatch, tmp_path):
    earlier = DAY - timedelta(days=1)
    _write_session(machine["projects"], "c.jsonl", [_assistant(_rid(5), 0, USAGE, [], day=earlier)])
    session_numbers.run()
    bad = machine["cfg"] / "session-numbers" / f"{DAY.date().isoformat()}.jsonl"
    elsewhere = tmp_path / "x.jsonl"
    elsewhere.write_text(bad.read_text())
    bad.unlink()
    bad.symlink_to(elsewhere)
    monkeypatch.setattr(
        session_numbers, "run", lambda: "session numbers: 0 request(s) over 0 day(s)"
    )
    out, desk = _send(machine, monkeypatch)
    assert out.startswith("sent logs-")
    assert (desk / "session-numbers" / f"{earlier.date().isoformat()}.jsonl").exists()
    st = json.loads((machine["cfg"] / "log-carry" / "state.json").read_text())
    assert f"{DAY.date().isoformat()}.jsonl" not in st["derived_days"]


def test_a_problem_is_said_even_when_nothing_else_is_new(machine, monkeypatch):
    out, _ = _send(machine, monkeypatch)
    assert out.startswith("sent logs-")
    line = _assistant(None, 1, USAGE, [])
    line.pop("requestId")
    with (machine["projects"] / "a.jsonl").open("a") as f:
        f.write(json.dumps(line) + "\n")
    out = log_carry.send({"mode": "ssh", "targets": ["u@desk"]})
    assert out.startswith("nothing new to send")
    assert "without a readable request were left out" in out


def test_a_session_file_too_big_to_read_is_said_but_does_not_hold_the_numbers_up(
    machine, monkeypatch
):
    monkeypatch.setattr(session_numbers, "MAX_FILE", 10)
    out = session_numbers.run()
    assert "2 session file(s) too big to read were left out" in out
    assert (machine["cfg"] / "session-numbers" / ".built-through").exists()


def test_an_unreadable_folder_holds_the_mark_and_is_read_again(machine):
    locked = machine["projects"].parent / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        out = session_numbers.run()
    finally:
        locked.chmod(0o700)
    assert "1 session file(s) or folder(s) could not be read" in out
    assert not (machine["cfg"] / "session-numbers" / ".built-through").exists()


def test_a_missing_session_folder_says_so_and_builds_nothing(machine):
    import shutil

    shutil.rmtree(machine["home"] / ".claude")
    assert (
        session_numbers.run() == "session numbers: none (projects is missing or not a plain folder)"
    )
    assert not list((machine["cfg"] / "session-numbers").glob("*.jsonl"))


def test_only_days_built_whole_are_sent(machine, monkeypatch):
    session_numbers.run()
    mark = machine["cfg"] / "session-numbers" / ".built-through"
    mark.write_text((DAY - timedelta(days=1)).date().isoformat())  # as if the last run failed
    monkeypatch.setattr(
        session_numbers, "run", lambda: "session numbers: 0 request(s) over 0 day(s)"
    )
    _, desk = _send(machine, monkeypatch)
    assert not (desk / "session-numbers" / f"{DAY.date().isoformat()}.jsonl").exists()
    mark.write_text(DAY.date().isoformat())  # a good run since
    log_carry.send({"mode": "ssh", "targets": ["u@desk"]})
    assert (desk / "session-numbers" / f"{DAY.date().isoformat()}.jsonl").exists()


def test_without_a_hold_words_list_every_skill_name_is_held(machine):
    (machine["cfg"] / "log-carry" / "hold-words.txt").unlink()
    session_numbers.run()
    _, lines = _written(machine)
    assert {x["skill"] for x in lines if x["kind"] == "skill"} == {"held_skill"}


def test_a_request_keeps_the_session_it_was_first_written_with(machine):
    session_numbers.run()
    for f in machine["projects"].iterdir():
        f.unlink()
    # Only a copy is left, naming another session, with the same output.
    _write_session(
        machine["projects"], "b.jsonl", [dict(x, sessionId=SID2) for x in _session_lines()]
    )
    session_numbers.run()
    _, lines = _written(machine)
    assert {x["session.id"] for x in lines if x["kind"] == "request"} == {SID}


def test_two_builds_at_once_do_not_run_together(machine):
    import fcntl

    out = machine["cfg"] / "session-numbers"
    out.mkdir(parents=True)
    with (out / ".lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert session_numbers.run() == "session numbers: none (another build is running)"
