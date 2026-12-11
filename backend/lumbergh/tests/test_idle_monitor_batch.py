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
