"""A repaint in an idle session is not finished work.

Idle Claude panes redraw on their own -- an update notice appearing, a hint
disappearing, a status line refreshing. Each redraw reads as a short burst of
"working" and, on going quiet again, used to flag the session as "done while you
were away": a long-untouched session claiming the user every half hour. Only an
episode that was real -- long enough, or answering input someone sent -- may flag.
"""

import lumbergh.idle_monitor as im
from lumbergh.idle_detector import SessionState


async def _noop(*_a, **_k):
    return None


def _monitor(monkeypatch, clock, marked):
    monitor = im.IdleMonitor()

    async def stub_capture(_name):
        return ["frame"]

    monkeypatch.setattr(im.time, "time", lambda: clock[0])
    monkeypatch.setattr(monitor, "_burst_capture", stub_capture)
    monkeypatch.setattr(monitor, "_persist_state", _noop)
    monkeypatch.setattr(im, "capture_pane_title", lambda _name: "")
    monkeypatch.setattr(im, "capture_pane_geometry", lambda _name: "100x40")
    monkeypatch.setattr(im.session_attention, "persist", _noop)
    monkeypatch.setattr(im.session_attention, "mark_attention", lambda n, s: marked.append((n, s)))
    monkeypatch.setattr(im.session_attention, "clear_unseen", lambda _n: None)
    return monitor


async def _poll(monitor, monkeypatch, state):
    monkeypatch.setattr(monitor, "_classify_burst", lambda *_a, **_k: state)
    await monitor._check_session("s")


async def _settle_idle(monitor, monkeypatch, marked):
    """Bring the session to a quiet idle baseline and forget that first flag."""
    await _poll(monitor, monkeypatch, SessionState.IDLE)
    marked.clear()


async def _episode(monitor, monkeypatch, clock, seconds):
    """Working for `seconds` (from first change to quiet), then idle."""
    await _poll(monitor, monkeypatch, SessionState.WORKING)
    clock[0] += seconds
    await _poll(monitor, monkeypatch, SessionState.IDLE)


async def test_a_single_repaint_flicker_does_not_flag(monkeypatch):
    clock, marked = [1000.0], []
    monitor = _monitor(monkeypatch, clock, marked)
    await _settle_idle(monitor, monkeypatch, marked)

    await _episode(monitor, monkeypatch, clock, 6.0)

    assert marked == []
    assert monitor.get_state("s") is SessionState.IDLE, "the state itself stays honest"


async def test_repeated_flickers_never_flag(monkeypatch):
    clock, marked = [1000.0], []
    monitor = _monitor(monkeypatch, clock, marked)
    await _settle_idle(monitor, monkeypatch, marked)

    for _ in range(5):
        clock[0] += 1800
        await _episode(monitor, monkeypatch, clock, 7.0)

    assert marked == []


async def test_real_output_for_thirty_seconds_flags(monkeypatch):
    clock, marked = [1000.0], []
    monitor = _monitor(monkeypatch, clock, marked)
    await _settle_idle(monitor, monkeypatch, marked)

    await _episode(monitor, monkeypatch, clock, 30.0)

    assert marked == [("s", "idle")]


async def test_a_short_prompted_answer_flags(monkeypatch):
    clock, marked = [1000.0], []
    monitor = _monitor(monkeypatch, clock, marked)
    await _settle_idle(monitor, monkeypatch, marked)

    clock[0] += 60
    monitor.note_input("s")
    clock[0] += 1
    await _episode(monitor, monkeypatch, clock, 6.0)

    assert marked == [("s", "idle")]


async def test_input_long_before_the_episode_does_not_count(monkeypatch):
    clock, marked = [1000.0], []
    monitor = _monitor(monkeypatch, clock, marked)
    await _settle_idle(monitor, monkeypatch, marked)

    monitor.note_input("s")
    clock[0] += 600
    await _episode(monitor, monkeypatch, clock, 6.0)

    assert marked == []


async def test_blocked_and_error_always_flag(monkeypatch):
    clock, marked = [1000.0], []
    monitor = _monitor(monkeypatch, clock, marked)
    await _settle_idle(monitor, monkeypatch, marked)

    await _poll(monitor, monkeypatch, SessionState.WORKING)
    clock[0] += 1
    await _poll(monitor, monkeypatch, SessionState.BLOCKED)
    await _poll(monitor, monkeypatch, SessionState.WORKING)
    clock[0] += 1
    await _poll(monitor, monkeypatch, SessionState.ERROR)

    assert marked == [("s", "blocked"), ("s", "error")]


async def test_a_viewed_session_is_never_flagged(monkeypatch):
    """Real work the user watched happen leaves nothing to come back to."""
    clock, marked = [1000.0], []
    monitor = _monitor(monkeypatch, clock, marked)
    # The real attention store, not the recorder: the viewer guard lives there.
    im.session_attention.reset()
    monkeypatch.setattr(im.session_attention, "mark_attention", _real_mark)
    im.session_attention.set_viewing("s", True)
    try:
        await _settle_idle(monitor, monkeypatch, marked)
        await _episode(monitor, monkeypatch, clock, 30.0)
        assert not im.session_attention.is_unseen("s")
    finally:
        im.session_attention.set_viewing("s", False)
        im.session_attention.reset()


_real_mark = im.session_attention.mark_attention
