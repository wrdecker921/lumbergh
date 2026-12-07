"""Claude Code hooks give an exact state that beats the screen guess."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import lumbergh.idle_monitor as im
import lumbergh.routers.agent as agent
from lumbergh import hook_state
from lumbergh.idle_detector import SessionState


@pytest.fixture(autouse=True)
def _clean():
    hook_state.reset()
    yield
    hook_state.reset()


@pytest.mark.parametrize(
    ("event", "ntype", "state"),
    [
        ("UserPromptSubmit", None, SessionState.WORKING),
        ("PostToolUse", None, SessionState.WORKING),
        ("PermissionRequest", None, SessionState.BLOCKED),
        ("Notification", "permission_prompt", SessionState.BLOCKED),
        ("Notification", "elicitation_dialog", SessionState.BLOCKED),
        ("Notification", "idle_prompt", SessionState.IDLE),
        ("Notification", "auth_success", None),
        ("Stop", None, SessionState.IDLE),
        ("SubagentStop", None, None),
    ],
)
def test_events_map_to_states(event, ntype, state):
    assert hook_state.interpret(event, ntype) is state


def test_session_start_and_end_hand_back_to_the_screen():
    hook_state.record("s", "Stop")
    assert hook_state.record("s", "SessionStart") == "reset"
    assert hook_state.current("s") is None


def test_the_endpoint_records_and_notes_input(monkeypatch):
    monkeypatch.setattr(agent, "_live_names", lambda: ["s"])
    noted = []
    monkeypatch.setattr(agent.idle_monitor, "note_input", lambda n: noted.append(n))
    app = FastAPI()
    app.include_router(agent.router)
    client = TestClient(app)

    r = client.post(
        "/api/agent/sessions/s/hook-event", json={"hook_event_name": "UserPromptSubmit"}
    )

    assert r.json()["result"] == "set:working"
    assert hook_state.current("s") is SessionState.WORKING
    assert noted == ["s"]
    assert (
        client.post(
            "/api/agent/sessions/nope/hook-event", json={"hook_event_name": "Stop"}
        ).status_code
        == 404
    )


async def _noop(*_a, **_k):
    return None


def _monitor(monkeypatch, clock, marked, screen):
    monitor = im.IdleMonitor()

    async def stub_capture(_n):
        return ["frame"]

    monkeypatch.setattr(im.time, "time", lambda: clock[0])
    monkeypatch.setattr(monitor, "_burst_capture", stub_capture)
    monkeypatch.setattr(monitor, "_persist_state", _noop)
    monkeypatch.setattr(im, "capture_pane_title", lambda _n: "")
    monkeypatch.setattr(im, "capture_pane_geometry", lambda _n: "100x40")
    monkeypatch.setattr(im.session_attention, "persist", _noop)
    monkeypatch.setattr(im.session_attention, "mark_attention", lambda n, s: marked.append((n, s)))
    monkeypatch.setattr(im.session_attention, "clear_unseen", lambda _n: None)
    monkeypatch.setattr(monitor, "_classify_burst", lambda *_a, **_k: screen[0])
    return monitor


async def test_a_repaint_cannot_make_a_hooked_idle_session_look_busy(monkeypatch):
    clock, marked, screen = [1000.0], [], [SessionState.IDLE]
    monitor = _monitor(monkeypatch, clock, marked, screen)
    hook_state.record("s", "Stop")
    await monitor._check_session("s")
    marked.clear()

    screen[0] = SessionState.WORKING  # the pane redrew itself
    await monitor._check_session("s")

    assert monitor.get_state("s") is SessionState.IDLE
    assert marked == []


async def test_a_short_hooked_turn_still_flags_done(monkeypatch):
    clock, marked, screen = [1000.0], [], [SessionState.IDLE]
    monitor = _monitor(monkeypatch, clock, marked, screen)
    await monitor._check_session("s")
    marked.clear()

    hook_state.record("s", "UserPromptSubmit")
    await monitor._check_session("s")
    clock[0] += 3  # a 3-second answer: too short for the screen rule, real for hooks
    hook_state.record("s", "Stop")
    await monitor._check_session("s")

    assert marked == [("s", "idle")]


async def test_a_hooked_permission_prompt_flags_blocked_at_once(monkeypatch):
    clock, marked, screen = [1000.0], [], [SessionState.WORKING]
    monitor = _monitor(monkeypatch, clock, marked, screen)
    hook_state.record("s", "UserPromptSubmit")
    await monitor._check_session("s")

    hook_state.record("s", "PermissionRequest")
    await monitor._check_session("s")

    assert monitor.get_state("s") is SessionState.BLOCKED
    assert marked == [("s", "blocked")]


async def test_a_prompt_the_screen_recognises_beats_a_hooked_idle(monkeypatch):
    clock, marked, screen = [1000.0], [], [SessionState.BLOCKED]
    monitor = _monitor(monkeypatch, clock, marked, screen)
    hook_state.record("s", "Stop")
    await monitor._check_session("s")
    assert monitor.get_state("s") is SessionState.BLOCKED


async def test_an_interrupted_turn_does_not_stay_working_forever(monkeypatch):
    clock, marked, screen = [1000.0], [], [SessionState.WORKING]
    monitor = _monitor(monkeypatch, clock, marked, screen)
    hook_state.record("s", "UserPromptSubmit")
    await monitor._check_session("s")  # pane changing: _last_change = 1000

    monitor._last_change["s"] = 1000.0
    screen[0] = SessionState.IDLE  # Esc pressed: no Stop hook, pane goes still
    clock[0] += im.IdleMonitor.HOOK_STALE_WORKING_SECONDS + 1
    await monitor._check_session("s")

    assert monitor.get_state("s") is SessionState.IDLE
    assert hook_state.current("s") is None


async def test_sessions_without_hooks_keep_the_screen_guess(monkeypatch):
    clock, marked, screen = [1000.0], [], [SessionState.WORKING]
    monitor = _monitor(monkeypatch, clock, marked, screen)
    await monitor._check_session("s")
    assert monitor.get_state("s") is SessionState.WORKING


def test_states_survive_a_restart(tmp_path):
    path = tmp_path / "hook_state.json"
    hook_state.load(path)
    hook_state.record("s", "Stop")
    hook_state.record("t", "PermissionRequest")
    hook_state.record("u", "Stop")
    hook_state.record("u", "SessionEnd")

    hook_state.reset()  # a new server process
    hook_state.load(path)

    assert hook_state.current("s") is SessionState.IDLE
    assert hook_state.current("t") is SessionState.BLOCKED
    assert hook_state.current("u") is None


def test_only_a_change_of_state_is_written(tmp_path, monkeypatch):
    hook_state.load(tmp_path / "hook_state.json")
    writes = []
    real = hook_state._save
    monkeypatch.setattr(hook_state, "_save", lambda: writes.append(1) or real())
    for _ in range(5):
        hook_state.record("s", "PostToolUse")
    hook_state.record("s", "Stop")
    assert len(writes) == 2  # idle -> working once, then working -> idle


def test_nothing_is_written_before_load(monkeypatch):
    writes = []
    monkeypatch.setattr(hook_state.Path, "write_text", lambda *a, **_k: writes.append(a))
    hook_state.record("s", "Stop")
    assert writes == []


def test_a_corrupt_file_starts_empty(tmp_path):
    path = tmp_path / "hook_state.json"
    path.write_text("{not json")
    hook_state.load(path)
    assert hook_state.current("s") is None


@pytest.mark.parametrize("content", ["[]", "null", '"x"', "3", '{"s": "idle"}', '{"s": [1]}'])
def test_a_wrongly_shaped_file_starts_empty(tmp_path, content):
    # Valid JSON that is not {name: [state, time]} must not stop the server starting.
    path = tmp_path / "hook_state.json"
    path.write_text(content)
    hook_state.load(path)
    assert hook_state.current("s") is None


def test_saves_happen_under_the_lock(tmp_path, monkeypatch):
    # R1: hook events come in on worker threads while the monitor forgets states; an
    # unlocked save iterated the dict while another thread changed it ("dictionary
    # changed size during iteration" out of a hook POST). While a save serialises the
    # states, no other thread may be able to take the lock.
    import threading

    hook_state.load(tmp_path / "hook_state.json")
    seen = []
    real_dumps = hook_state.json.dumps

    def dumps(obj, *a, **k):
        def other():
            got = hook_state._lock.acquire(blocking=False)
            if got:
                hook_state._lock.release()
            seen.append(got)

        t = threading.Thread(target=other)
        t.start()
        t.join()
        return real_dumps(obj, *a, **k)

    monkeypatch.setattr(hook_state.json, "dumps", dumps)
    hook_state.record("s", "Stop")
    hook_state.forget("s")
    assert seen == [False, False]


def test_old_saved_states_are_dropped_at_startup(tmp_path, monkeypatch):
    # R2: while the server was down a session may have been answered; a restored
    # "needs you" older than the bound must not stand until the next prompt.
    import json as _json
    import time as _time

    path = tmp_path / "hook_state.json"
    now = _time.time()
    path.write_text(_json.dumps({"old": ["blocked", now - 7200], "new": ["blocked", now - 60]}))
    hook_state.load(path)
    assert hook_state.current("old") is None
    assert hook_state.current("new") is SessionState.BLOCKED

    hook_state.reset()
    monkeypatch.setenv("LUMBERGH_HOOK_RESTORE_MAX_AGE", "30")
    hook_state.load(path)
    assert hook_state.current("new") is None
