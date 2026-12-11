"""Idle CPU: one tmux call per poll for every pane's title and size, and quiet
sessions looked at less often - without any session showing a stale state for long."""

import subprocess

import lumbergh.idle_monitor as im
import lumbergh.tmux_pty as tp
from lumbergh.idle_detector import SessionState


async def _noop(*_a, **_k):
    return None


def test_every_windows_active_pane_title_and_size_come_from_one_call(monkeypatch):
    calls = []

    def fake_run(cmd, **_kw):
        calls.append(cmd)
        out = "@1\t0\tbash\t80x24\n@1\t1\t✳ Claude Code\t107x60\n@2\t1\tdone: tests pass\t120x40\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(tp.subprocess, "run", fake_run)
    info = tp.pane_info_by_window()
    assert len(calls) == 1
    assert calls[0][1:3] == ["list-panes", "-a"]
    assert info == {"@1": ("✳ Claude Code", "107x60"), "@2": ("done: tests pass", "120x40")}


def test_a_failed_listing_is_empty_not_an_error(monkeypatch):
    monkeypatch.setattr(
        tp.subprocess, "run", lambda cmd, **_k: subprocess.CompletedProcess(cmd, 1, "", "no server")
    )
    assert tp.pane_info_by_window() == {}


async def test_a_check_uses_the_polls_listing_instead_of_two_calls(monkeypatch):
    monitor = im.IdleMonitor()

    async def frames(_name):
        return ["frame"]

    monkeypatch.setattr(monitor, "_burst_capture", frames)
    monkeypatch.setattr(monitor, "_persist_state", _noop)
    monkeypatch.setattr(im.session_attention, "persist", _noop)
    monkeypatch.setattr(im.session_attention, "mark_attention", lambda *_a: None)
    monkeypatch.setattr(im.session_attention, "clear_unseen", lambda _n: None)
    monkeypatch.setattr(im, "tmux_ref", lambda _n: "@7")
    asked = []
    monkeypatch.setattr(im, "capture_pane_title", lambda r: asked.append(("title", r)) or "")
    monkeypatch.setattr(im, "capture_pane_geometry", lambda r: asked.append(("size", r)) or "")
    monitor._pane_info = {"@7": ("✳ Claude Code", "107x60")}
    await monitor._check_session("s")
    assert asked == []
    # A ref the listing does not have (a target no pass has resolved yet) asks tmux.
    monitor._pane_info = {}
    await monitor._check_session("s")
    assert ("title", "@7") in asked
    assert ("size", "@7") in asked
    assert monitor.get_state("s") in (SessionState.WORKING, SessionState.IDLE)


# Quiet sessions: idle for QUIET_AFTER_SECONDS with nothing happening are looked at
# every QUIET_INTERVAL_SECONDS with one snapshot, and snap back at once on any sign of life.


def _quiet_monitor(monkeypatch, now=10_000.0):
    monitor = im.IdleMonitor()
    monkeypatch.setattr(im.time, "time", lambda: now)
    monkeypatch.setattr(im, "_watched", lambda _t: False)
    monitor._states["s"] = SessionState.IDLE
    monitor._state_since["s"] = now - im.IdleMonitor.QUIET_AFTER_SECONDS - 1
    monitor._checked_at["s"] = now - 3
    return monitor


def test_a_long_idle_session_is_looked_at_only_every_quiet_interval(monkeypatch):
    monitor = _quiet_monitor(monkeypatch)
    assert monitor._quiet("s")
    assert not monitor._due("s")  # checked 3 s ago
    monitor._checked_at["s"] -= im.IdleMonitor.QUIET_INTERVAL_SECONDS
    assert monitor._due("s")


def test_a_recently_idle_session_is_still_checked_every_poll(monkeypatch):
    monitor = _quiet_monitor(monkeypatch)
    monitor._state_since["s"] = 10_000.0 - 30
    assert not monitor._quiet("s")
    assert monitor._due("s")


def test_any_sign_of_life_snaps_back_to_every_poll(monkeypatch):
    for wake in ("hook", "input", "browser", "state"):
        monitor = _quiet_monitor(monkeypatch)
        if wake == "hook":
            monitor.note_hook("s")
        elif wake == "input":
            monitor.note_input("s")
        elif wake == "browser":
            monkeypatch.setattr(im, "_watched", lambda _t: True)
        else:
            monitor._states["s"] = SessionState.BLOCKED  # a waiting permission prompt
        assert not monitor._quiet("s"), wake
        assert monitor._due("s"), wake


async def test_a_quiet_session_takes_one_snapshot_and_a_change_wakes_it(monkeypatch):
    monitor = _quiet_monitor(monkeypatch)
    taken = []

    def capture(_ref):
        taken.append(1)
        return "new text on screen"

    monkeypatch.setattr(im, "capture_pane_content", capture)
    monkeypatch.setattr(im.asyncio, "sleep", _noop)
    monitor._quiet_now = {"s"}
    frames = await monitor._burst_capture("s")
    assert len(frames) == 1
    # The one snapshot differs from what was last seen: the session is working again,
    # so it is no longer quiet and goes back to the full burst every poll.
    monitor._fingerprints["s"] = "something else"
    state = monitor._classify_burst("s", frames, 10_000.0, "")
    assert state is SessionState.WORKING
    monitor._states["s"] = state
    assert not monitor._quiet("s")
