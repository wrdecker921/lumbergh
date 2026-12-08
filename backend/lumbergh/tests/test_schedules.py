"""What a session scheduled for itself, so a restart can skip it or ask first."""

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import lumbergh.routers.agent as agent
from lumbergh import hook_state, schedules


@pytest.fixture(autouse=True)
def _clean():
    schedules.reset()
    hook_state.reset()
    yield
    schedules.reset()
    hook_state.reset()


def test_a_cron_job_is_recorded_and_deleted_by_id():
    schedules.record_tool(
        "s",
        "CronCreate",
        {"cron": "7 * * * *", "prompt": "check the soak"},
        "Scheduled job id abc123",
    )
    assert schedules.summary("s") == ["recurring cron 7 * * * *: check the soak"]
    schedules.record_tool("s", "CronDelete", {"id": "abc123"})
    assert schedules.active("s") == []


def test_a_one_shot_job_is_forgotten_when_its_prompt_fires():
    schedules.record_tool(
        "s",
        "CronCreate",
        {"cron": "30 14 8 12 *", "prompt": "Check soak #2 results", "recurring": False},
    )
    schedules.on_prompt("s", "something else")
    assert len(schedules.active("s")) == 1
    schedules.on_prompt("s", "Check soak #2 results")
    assert schedules.active("s") == []


def test_a_loop_wake_up_is_replaced_by_the_next_and_ends_with_stop():
    schedules.record_tool("s", "ScheduleWakeup", {"delaySeconds": 1200, "reason": "watch CI"})
    schedules.record_tool("s", "ScheduleWakeup", {"delaySeconds": 600, "reason": "watch CI again"})
    assert [j["reason"] for j in schedules.active("s")] == ["watch CI again"]
    schedules.record_tool("s", "ScheduleWakeup", {"stop": True})
    assert schedules.active("s") == []


def test_an_overdue_loop_wake_up_expires(monkeypatch):
    schedules.record_tool("s", "ScheduleWakeup", {"delaySeconds": 60, "reason": "x"})
    later = time.time() + 60 + schedules.LOOP_GRACE_SECONDS + 1
    monkeypatch.setattr(schedules.time, "time", lambda: later)
    assert schedules.active("s") == []


def test_records_survive_a_restart(tmp_path):
    path = tmp_path / "schedules.json"
    schedules.load(path)
    schedules.record_tool("s", "CronCreate", {"cron": "0 9 * * *", "prompt": "soak"})
    schedules.reset()
    schedules.load(path)
    assert len(schedules.active("s")) == 1


def test_hook_events_keep_the_record(monkeypatch):
    monkeypatch.setattr(agent, "_live_names", lambda: ["s"])
    client = TestClient(_app())
    url = "/api/agent/sessions/s/hook-event"
    client.post(
        url,
        json={
            "hook_event_name": "PostToolUse",
            "tool_name": "CronCreate",
            "tool_input": {"cron": "7 * * * *", "prompt": "check the soak"},
            "tool_response": "id: j1",
        },
    )
    assert len(schedules.active("s")) == 1
    client.post(url, json={"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {}})
    assert len(schedules.active("s")) == 1  # other tools don't touch it
    client.post(url, json={"hook_event_name": "SessionStart"})
    assert schedules.active("s") == []  # a new Claude process holds nothing


def _app():
    app = FastAPI()
    app.include_router(agent.router)
    return app


def _sessions_client(monkeypatch, restarted):
    from lumbergh import agent_restart
    from lumbergh.idle_detector import SessionState
    from lumbergh.idle_monitor import idle_monitor
    from lumbergh.routers import sessions

    monkeypatch.setattr(sessions, "get_live_sessions", lambda: {"s": {}})
    monkeypatch.setattr(idle_monitor, "get_state", lambda _n: SessionState.IDLE)

    async def fake_restart(ref, _cmd):
        restarted.append(ref)

    monkeypatch.setattr(agent_restart, "restart_agent", fake_restart)
    app = FastAPI()
    app.include_router(sessions.router)
    return TestClient(app)


def test_restart_asks_first_when_work_is_scheduled(monkeypatch):
    restarted = []
    client = _sessions_client(monkeypatch, restarted)
    schedules.record_tool("s", "CronCreate", {"cron": "7 * * * *", "prompt": "check the soak"})
    r = client.post("/api/sessions/s/restart-agent")
    assert r.status_code == 409
    assert "check the soak" in r.json()["detail"]
    assert restarted == []
    assert client.post("/api/sessions/s/restart-agent?confirm=true").status_code == 200
    assert len(restarted) == 1


def test_restart_needs_no_confirmation_without_scheduled_work(monkeypatch):
    restarted = []
    client = _sessions_client(monkeypatch, restarted)
    assert client.post("/api/sessions/s/restart-agent").status_code == 200
    assert len(restarted) == 1


def test_compact_and_clear_keep_the_record_a_new_process_clears_it(monkeypatch):
    # Self-review R1: every SessionStart cleared it, /compact and /clear included.
    monkeypatch.setattr(agent, "_live_names", lambda: ["s"])
    client = TestClient(_app())
    url = "/api/agent/sessions/s/hook-event"
    schedules.record_tool("s", "CronCreate", {"cron": "7 * * * *", "prompt": "soak"})
    for source in ("compact", "clear"):
        client.post(url, json={"hook_event_name": "SessionStart", "source": source})
        assert len(schedules.active("s")) == 1, source
    client.post(url, json={"hook_event_name": "SessionStart", "source": "resume"})
    assert schedules.active("s") == []


def test_the_job_id_is_read_from_json_and_python_style_responses():
    # Self-review R2: the hook sent str(dict), whose quotes defeated the id pattern.
    assert schedules._job_id('{"id": "j1abc"}') == "j1abc"
    assert schedules._job_id("{'id': 'j1abc'}") == "j1abc"
    assert schedules._job_id("Scheduled. Job ID: 7f3a9c") == "7f3a9c"
    schedules.record_tool(
        "s", "CronCreate", {"cron": "7 * * * *", "prompt": "x"}, '{"id": "j1abc"}'
    )
    schedules.record_tool("s", "CronDelete", {"id": "j1abc"})
    assert schedules.active("s") == []


def test_an_empty_one_shot_prompt_does_not_clear_on_any_prompt():
    # Self-review R4 edge: startswith("") matched every prompt.
    schedules.record_tool(
        "s", "CronCreate", {"cron": "1 2 3 4 *", "prompt": "", "recurring": False}
    )
    schedules.on_prompt("s", "anything")
    assert len(schedules.active("s")) == 1


def test_bad_inputs_never_break_the_record(tmp_path):
    # Self-review R5.
    path = tmp_path / "schedules.json"
    path.write_text('{"s": [{"expires": 9999999999}]}')  # no kind
    schedules.load(path)
    assert schedules.summary("s") == []
    schedules.record_tool("s", "ScheduleWakeup", {"delaySeconds": "soon", "reason": "x"})
    assert len(schedules.active("s")) == 1


def test_a_saved_cron_entry_missing_fields_does_not_break_prompts(tmp_path):
    # Re-check R1: on_prompt read j["recurring"] / j["prompt"] directly.
    path = tmp_path / "schedules.json"
    path.write_text('{"s": [{"kind": "cron", "expires": 9999999999}]}')
    schedules.load(path)
    schedules.on_prompt("s", "x")
    assert len(schedules.active("s")) == 1
