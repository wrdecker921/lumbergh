"""Following signed plugin releases (QUA-326): on/off rules, what the line shows, and an
Update that only ever runs Claude's own command against the checked copy."""

import json
import subprocess

import pytest

from lumbergh import plugin_follow as pf


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(pf, "HOME", tmp_path)
    monkeypatch.setattr(pf, "DEV_SANDBOX", False)
    (tmp_path / ".config" / "lumbergh").mkdir(parents=True)
    return tmp_path


def _follow(_home):
    pf.follow_file().write_text("repo=git@example.invalid:me/plugins.git\n")


def _release(home, version="0.6.0", market="mkt"):
    rel = home / ".local/share/lumbergh/plugin-releases/flow/releases/abc"
    (rel / ".claude-plugin").mkdir(parents=True)
    (rel / "plugins/flow/.claude-plugin").mkdir(parents=True)
    (rel / ".claude-plugin/marketplace.json").write_text(
        json.dumps({"name": market, "plugins": [{"name": "flow", "source": "./plugins/flow"}]})
    )
    (rel / "plugins/flow/.claude-plugin/plugin.json").write_text(json.dumps({"version": version}))
    (rel / ".lumbergh-release").write_text(f"commit={'a' * 40}\ntag=flow--v{version}\n")
    pf.current().symlink_to("releases/abc")
    return rel


def _claude_state(home, *, installed="0.5.0", path=None, market="mkt"):
    plugins = home / ".claude" / "plugins"
    plugins.mkdir(parents=True, exist_ok=True)
    (plugins / "installed_plugins.json").write_text(
        json.dumps({"plugins": {f"flow@{market}": [{"version": installed}]}})
    )
    src = {"source": "directory", "path": str(path)} if path else {"source": "github"}
    (plugins / "known_marketplaces.json").write_text(json.dumps({market: {"source": src}}))


def test_off_until_set_up(home):
    assert pf.enabled()[0] is False
    _follow(home)
    assert pf.enabled()[0] is True


def test_never_on_the_machine_that_signs(home):
    _follow(home)
    pf.plugin_key().touch()
    on, why = pf.enabled()
    assert on is False
    assert "signs" in why


def test_the_line_shows_installed_and_newest_checked(home):
    _follow(home)
    _release(home)
    _claude_state(home, path=pf.current())
    s = pf.status()
    assert s["installed"] == "0.5.0"
    assert s["verified"]["version"] == "0.6.0"
    assert s["pointsAtCopy"] is True
    assert s["updateAvailable"] is True


def test_no_update_while_the_marketplace_points_at_github(home, monkeypatch):
    _follow(home)
    _release(home)
    _claude_state(home, path=None)
    ran = []
    monkeypatch.setattr(pf.subprocess, "run", lambda *a, **_k: ran.append(a))
    assert pf.status()["updateAvailable"] is False
    r = pf.update()
    assert r["ok"] is False
    assert "does not point at the checked copy" in r["detail"]
    assert ran == []


def test_update_runs_claudes_own_commands_only(home, monkeypatch):
    _follow(home)
    _release(home)
    _claude_state(home, path=pf.current())
    monkeypatch.setattr(pf, "_claude", lambda: "/bin/claude")
    calls = []

    def fake_run(args, **_kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(pf.subprocess, "run", fake_run)
    r = pf.update()
    assert r["ok"] is True
    assert calls == [
        ["/bin/claude", "plugin", "marketplace", "update", "mkt"],
        ["/bin/claude", "plugin", "update", "flow@mkt"],
    ]


@pytest.mark.usefixtures("home")
def test_update_does_nothing_when_off(monkeypatch):
    ran = []
    monkeypatch.setattr(pf.subprocess, "run", lambda *a, **_k: ran.append(a))
    assert pf.update()["ok"] is False
    assert ran == []


def test_a_marketplace_listing_the_plugin_twice_shows_no_version(home):
    _follow(home)
    rel = _release(home)
    (rel / ".claude-plugin/marketplace.json").write_text(json.dumps({"name": "mkt", "plugins": [
        {"name": "flow", "source": "./plugins/flow"},
        {"name": "flow", "source": "./plugins/flow"},
    ]}))  # fmt: skip
    assert pf.verified()["version"] is None


def test_only_a_directory_marketplace_counts_as_the_copy(home):
    _follow(home)
    _release(home)
    _claude_state(home, path=pf.current())
    known = home / ".claude/plugins/known_marketplaces.json"
    known.write_text(json.dumps({"mkt": {"source": {"source": "git", "path": str(pf.current())}}}))
    assert pf.points_at_copy("mkt") is False
