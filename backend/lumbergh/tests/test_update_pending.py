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


def _fake_proc_exe(ar, monkeypatch, target):
    """/proc/<pid>/exe points at ``target``; every other link resolves for real."""
    real = ar.os.readlink
    monkeypatch.setattr(
        ar.os,
        "readlink",
        lambda p, *a, **k: str(target) if str(p).startswith("/proc/") else real(p, *a, **k),
    )


def _native_install(tmp_path, running, current):
    """Claude Code's native installer: one file per version under
    ~/.local/share/claude/versions/, and ~/.local/bin/claude linking to the current one."""
    versions = tmp_path / ".local" / "share" / "claude" / "versions"
    versions.mkdir(parents=True)
    for v in {running, current}:
        (versions / v).write_text("bin")
    launcher = tmp_path / ".local" / "bin" / "claude"
    launcher.parent.mkdir(parents=True)
    launcher.symlink_to(versions / current)
    return versions


def test_a_native_install_with_a_newer_current_version_means_an_update_is_waiting(
    tmp_path, monkeypatch
):
    import lumbergh.agent_restart as ar

    versions = _native_install(tmp_path, running="2.1.330", current="2.1.341")
    monkeypatch.setattr(ar, "_agent_pids", lambda _ref: [42])
    _fake_proc_exe(ar, monkeypatch, versions / "2.1.330")
    monkeypatch.setattr(ar, "_launchers", lambda: [tmp_path / ".local" / "bin" / "claude"])
    assert ar.agent_binary_replaced("@1")


def test_a_native_install_running_the_current_version_has_no_update(tmp_path, monkeypatch):
    import lumbergh.agent_restart as ar

    versions = _native_install(tmp_path, running="2.1.341", current="2.1.341")
    monkeypatch.setattr(ar, "_agent_pids", lambda _ref: [42])
    _fake_proc_exe(ar, monkeypatch, versions / "2.1.341")
    monkeypatch.setattr(ar, "_launchers", lambda: [tmp_path / ".local" / "bin" / "claude"])
    assert not ar.agent_binary_replaced("@1")


def test_a_launcher_pointing_somewhere_else_stays_quiet(tmp_path, monkeypatch):
    # A different `claude` (e.g. an npm one) on this process's PATH says nothing about
    # a native-install session: no marker rather than a wrong one.
    import lumbergh.agent_restart as ar

    versions = _native_install(tmp_path, running="2.1.330", current="2.1.330")
    other = tmp_path / "npm" / "claude.exe"
    other.parent.mkdir()
    other.write_text("bin")
    _fake_proc_exe(ar, monkeypatch, versions / "2.1.330")
    monkeypatch.setattr(ar, "_agent_pids", lambda _ref: [42])
    monkeypatch.setattr(ar, "_launchers", lambda: [other])
    assert not ar.agent_binary_replaced("@1")
