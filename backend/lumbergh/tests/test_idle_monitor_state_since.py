import pytest

import lumbergh.idle_monitor as im
from lumbergh import hook_state


@pytest.fixture(autouse=True)
def _clean():
    hook_state.reset()
    yield
    hook_state.reset()


def test_state_since_tracked_on_change(monkeypatch):
    monitor = im.IdleMonitor()
    t = [1000.0]
    monkeypatch.setattr(im.time, "time", lambda: t[0])
    monitor._record_state_change("s", im.SessionState.WORKING)
    t[0] = 1005.0
    assert 4.9 < monitor.state_since_seconds("s") < 5.1
    assert monitor.state_since_seconds("unknown") is None


async def _noop(*_a, **_k):
    return None


async def test_a_turn_that_ends_while_already_idle_restarts_the_idle_age(monkeypatch):
    """A reply that calls no tools, to no typed prompt, sends only a Stop: idle -> idle."""
    monitor = im.IdleMonitor()
    clock = [1000.0]
    persisted = []

    async def frames(_name):
        return ["frame"]

    async def persist(name, state):
        persisted.append((name, state))

    monkeypatch.setattr(im.time, "time", lambda: clock[0])
    monkeypatch.setattr(monitor, "_burst_capture", frames)
    monkeypatch.setattr(monitor, "_persist_state", persist)
    monkeypatch.setattr(monitor, "_binary_replaced", _noop)
    monkeypatch.setattr(monitor, "_maybe_drive_babysit", _noop)
    monkeypatch.setattr(monitor, "_update_question_detection", lambda *_a: None)
    monkeypatch.setattr(im, "capture_pane_title", lambda _r: "")
    monkeypatch.setattr(im, "capture_pane_geometry", lambda _r: "")
    monkeypatch.setattr(im.session_attention, "persist", _noop)
    marked = []
    monkeypatch.setattr(
        im.session_attention, "mark_attention", lambda name, _state: marked.append(name)
    )

    hook_state.record("s", "Stop")
    clock[0] += 1
    await monitor._check_session("s")
    monitor._question_checked.add("s")
    monitor._needs_answer["s"] = "asked in the first turn"
    marked.clear()
    persisted.clear()

    # The idle_prompt notification a minute later is not a turn: the age keeps counting.
    clock[0] += 60
    hook_state.record("s", "Notification", "idle_prompt")
    await monitor._check_session("s")
    assert monitor.state_since_seconds("s") == 60
    assert persisted == []
    assert monitor.needs_answer("s")

    clock[0] += 2000
    hook_state.record("s", "Stop")
    clock[0] += 1
    await monitor._check_session("s")
    assert monitor.state_since_seconds("s") == 0
    assert persisted == [("s", im.SessionState.IDLE)]
    assert "s" not in monitor._question_checked
    assert not monitor.needs_answer("s")
    assert marked == []

    # The same Stop restarts it once, not on every poll.
    clock[0] += 30
    await monitor._check_session("s")
    assert monitor.state_since_seconds("s") == 30
    assert len(persisted) == 1


async def test_a_turn_end_does_not_turn_a_blocked_session_idle(monkeypatch):
    """A prompt the screen recognises beats a hooked idle, so the state stays blocked."""
    monitor = im.IdleMonitor()
    monkeypatch.setattr(monitor, "_persist_state", _noop)
    monitor._states["s"] = im.SessionState.BLOCKED
    monitor._state_since["s"] = 1000.0
    hook_state.record("s", "Stop")
    await monitor._restart_idle_if_turn_ended("s")
    assert monitor.get_state("s") is im.SessionState.BLOCKED
    assert monitor._state_since["s"] == 1000.0
