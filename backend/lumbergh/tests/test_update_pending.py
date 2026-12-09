# ruff: noqa: RUF001 - real Claude Code footer glyphs
"""A session whose Claude Code shows "restart to apply" is marked as having an update."""

from lumbergh.idle_monitor import update_pending_in


def test_the_update_footer_is_recognised():
    pane = "❯ \n  ✔ Update installed · restart to apply\n  ⏵⏵ auto mode on"
    assert update_pending_in(pane)


def test_the_newer_wording_is_recognised():
    # Claude Code 2.1.3xx, seen on the laptop 2026-12-09 (rhythm-pulse).
    assert update_pending_in("  ⏵⏵ auto mode on\n  ✓ Update installed · Restart to update")


def test_colour_codes_do_not_hide_it():
    assert update_pending_in("\x1b[32m✔ Update installed\x1b[0m · \x1b[1mRestart to apply\x1b[0m")


def test_an_ordinary_pane_has_no_update():
    assert not update_pending_in("❯ \n  Opus 5.5  week 13%\n  ⏵⏵ auto mode on")


def test_a_replaced_program_file_means_an_update_is_waiting(monkeypatch):
    import lumbergh.agent_restart as ar

    monkeypatch.setattr(ar, "_agent_pids", lambda _ref: [41, 42])
    links = {"/proc/41/exe": "/usr/bin/bash", "/proc/42/exe": "/opt/claude.exe (deleted)"}
    monkeypatch.setattr(ar.os, "readlink", lambda p: links[p])
    assert ar.agent_binary_replaced("@1")

    links["/proc/42/exe"] = "/opt/claude.exe"
    assert not ar.agent_binary_replaced("@1")
