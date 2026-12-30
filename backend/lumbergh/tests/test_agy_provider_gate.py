"""agy (and gemini-cli) are opt-in per machine: LUMBERGH_AGY=on in workstation.env.

The point of the gate is the work laptop: it installs the same signed ships, and
Billy's personal Google sign-in must never be used — or offered — there. So every
test here runs both sides of the switch, and the off side is the default.
"""

import pytest
from fastapi import HTTPException

from lumbergh import workstation
from lumbergh.providers import (
    PROVIDERS,
    ProviderDisabledError,
    enabled_providers,
    get_launch_command,
    is_enabled,
)


@pytest.fixture(autouse=True)
def _isolated_switch(monkeypatch, tmp_path):
    """No test reads this machine's real workstation.env or leaves the cache warm."""
    monkeypatch.setattr(workstation, "CONFIG_DIR", tmp_path)
    monkeypatch.delenv("LUMBERGH_AGY", raising=False)
    workstation.setting.cache_clear()
    yield
    workstation.setting.cache_clear()


def _switch_on(monkeypatch):
    monkeypatch.setenv("LUMBERGH_AGY", "on")
    workstation.setting.cache_clear()


# The registry entry


def test_agy_is_registered_with_label_and_fresh_command():
    assert PROVIDERS["agy"] == {
        "launch": "agy --continue",
        "fresh": "agy",
        "label": "Antigravity CLI",
    }


def test_agy_launch_never_carries_a_dangerous_flag():
    for key in ("launch", "fresh"):
        for forbidden in ("--hub", "--remote-control", "--dangerously-skip-permissions"):
            assert forbidden not in PROVIDERS["agy"].get(key, "")


def test_targets_knows_the_agy_binary():
    from lumbergh.targets import AGENT_COMMANDS

    assert "agy" in AGENT_COMMANDS


# The switch itself


def test_gated_providers_are_off_by_default():
    assert not is_enabled("agy")
    assert not is_enabled("gemini-cli")
    assert is_enabled("claude-code")


def test_the_switch_turns_both_google_providers_on(monkeypatch):
    _switch_on(monkeypatch)
    assert is_enabled("agy")
    assert is_enabled("gemini-cli")


@pytest.mark.parametrize("value", ["", "off", "ON ", "1", "true"])
def test_only_the_exact_word_on_counts(monkeypatch, value):
    # "absent, empty or anything else = off" — a half-set switch stays safe.
    # (Case is forgiven, stray content is not.)
    monkeypatch.setenv("LUMBERGH_AGY", value)
    workstation.setting.cache_clear()
    assert is_enabled("agy") is (value.strip().lower() == "on")


def test_the_file_works_too(tmp_path):
    (tmp_path / "workstation.env").write_text("LUMBERGH_WORKSTATION=desktop\nLUMBERGH_AGY=on\n")
    workstation.setting.cache_clear()
    assert is_enabled("agy")


def test_enabled_providers_hides_gated_ones(monkeypatch):
    assert "agy" not in enabled_providers()
    assert "gemini-cli" not in enabled_providers()
    _switch_on(monkeypatch)
    assert set(enabled_providers()) == set(PROVIDERS)


# get_launch_command — the one point every launch path resolves through


def test_launching_agy_is_refused_when_off():
    with pytest.raises(ProviderDisabledError, match="switched off on this machine"):
        get_launch_command("agy")


def test_a_gated_default_agent_is_refused_not_silently_replaced():
    # A settings.json restored from the desktop could carry defaultAgent=agy.
    with pytest.raises(ProviderDisabledError):
        get_launch_command(None, "agy")


def test_launching_agy_works_when_on(monkeypatch):
    _switch_on(monkeypatch)
    assert get_launch_command("agy") == "agy --continue"
    assert get_launch_command("agy", fresh=True) == "agy"


def test_gemini_cli_rides_the_same_switch(monkeypatch):
    with pytest.raises(ProviderDisabledError):
        get_launch_command("gemini-cli")
    _switch_on(monkeypatch)
    assert get_launch_command("gemini-cli") == "gemini"


def test_unknown_providers_still_fall_back_to_claude():
    assert get_launch_command("no-such-agent") == PROVIDERS["claude-code"]["launch"]


# Settings endpoints


def test_settings_updates_reject_a_gated_default_agent(monkeypatch):
    from lumbergh.routers.settings import SettingsUpdate, _validate_updates

    with pytest.raises(HTTPException, match="switched off"):
        _validate_updates(SettingsUpdate(defaultAgent="agy"))
    _switch_on(monkeypatch)
    assert _validate_updates(SettingsUpdate(defaultAgent="agy"))["defaultAgent"] == "agy"


def test_settings_updates_reject_a_gated_bill_harness(monkeypatch):
    from lumbergh.routers.settings import BillSettings, SettingsUpdate, _validate_updates

    with pytest.raises(HTTPException, match="switched off"):
        _validate_updates(SettingsUpdate(bill=BillSettings(harness="gemini-cli")))
    _switch_on(monkeypatch)
    data = _validate_updates(SettingsUpdate(bill=BillSettings(harness="gemini-cli")))
    assert data["bill"]["harness"] == "gemini-cli"


# Forking


def test_a_gated_provider_cannot_be_forked(monkeypatch):
    from lumbergh.fork import fork_launch_command

    assert fork_launch_command("agy", "abc123") is None
    _switch_on(monkeypatch)
    # Enabled but with no fork template: still None, just no longer because of the gate.
    assert fork_launch_command("agy", "abc123") is None
    assert fork_launch_command("claude-code", "abc123") is not None


# Recreate after a reboot


@pytest.fixture
def launched(monkeypatch):
    calls: list[tuple[str, str | None]] = []
    from lumbergh.routers import sessions

    monkeypatch.setattr(
        sessions,
        "create_tmux_session",
        lambda name, _workdir, launch_command=None: calls.append((name, launch_command)),
    )
    monkeypatch.setattr("lumbergh.routers.settings.get_settings", lambda: {"defaultAgent": None})
    return calls


def test_recreate_keeps_the_session_on_its_own_provider(launched, tmp_path):
    # The old copy dropped the provider and always started Claude.
    from lumbergh.routers import sessions

    sessions.recreate_tmux_session("c", tmp_path, {"type": "direct", "agent_provider": "cursor"})
    assert launched == [("c", PROVIDERS["cursor"]["launch"])]


def test_recreate_launches_agy_when_opted_in(launched, tmp_path, monkeypatch):
    from lumbergh.routers import sessions

    _switch_on(monkeypatch)
    sessions.recreate_tmux_session("a", tmp_path, {"type": "direct", "agent_provider": "agy"})
    assert launched == [("a", "agy --continue")]


def test_a_stored_gated_session_is_not_relaunched_as_claude(launched, tmp_path):
    # e.g. a sessions.json restored onto a machine that never opted in.
    from lumbergh.routers import sessions

    with pytest.raises(ProviderDisabledError):
        sessions.recreate_tmux_session("a", tmp_path, {"type": "direct", "agent_provider": "agy"})
    assert launched == []


@pytest.mark.asyncio
async def test_the_boot_path_logs_and_skips_a_gated_session(tmp_path, monkeypatch, caplog):
    """session_manager's auto-recreate turns the refusal into the ValueError its
    callers already treat as "this session cannot come back", with the reason logged
    — the stored session is never silently relaunched as Claude."""
    from lumbergh import session_manager as sm

    spawned: list[str] = []

    class _LostPty:
        def __init__(self, name):
            self.name = name
            self.cols = self.rows = 0

        def spawn(self):
            spawned.append(self.name)
            raise ValueError("no tmux session")

    monkeypatch.setattr(sm, "TmuxPtySession", _LostPty)
    monkeypatch.setattr(
        "lumbergh.routers.sessions.get_stored_sessions",
        lambda: {"a": {"type": "direct", "agent_provider": "agy", "workdir": str(tmp_path)}},
    )
    monkeypatch.setattr("lumbergh.routers.settings.get_settings", lambda: {"defaultAgent": None})
    created: list[str] = []
    monkeypatch.setattr(
        "lumbergh.routers.sessions.create_tmux_session",
        lambda _name, _workdir, launch_command=None: created.append(launch_command),
    )

    manager = sm.SessionManager()
    with pytest.raises(ValueError, match="switched off on this machine"):
        await manager.register_client("a", object())

    assert created == []  # not relaunched as anything, least of all Claude
    assert any("Not recreating 'a'" in r.message for r in caplog.records)


# The restart detector and the PR-opinion guard know the new binaries


def test_agy_remote_control_flag_counts_as_remote():
    from lumbergh.agent_restart import REMOTE_ARGS

    assert "--remote-control" in REMOTE_ARGS


def test_the_pr_opinion_guard_watches_agy_and_gemini():
    from lumbergh.hooks.pr_opinion_guard import SENDS

    assert "agy" in SENDS
    assert "gemini" in SENDS


# Round-1 review fixes: a refusal must cost nothing


@pytest.mark.asyncio
async def test_reset_refusal_kills_nothing(monkeypatch, tmp_path):
    """A gated provider must refuse the reset BEFORE any window is killed,
    leaving the running session untouched instead of a bare shell."""
    from lumbergh.routers import sessions

    killed: list[list[str]] = []
    monkeypatch.setattr(sessions.subprocess, "run", lambda cmd, **_k: killed.append(cmd))
    monkeypatch.setattr(sessions, "get_live_sessions", lambda: {"g": {}})
    monkeypatch.setattr(
        sessions,
        "get_stored_sessions",
        lambda: {"g": {"type": "direct", "agent_provider": "gemini-cli", "workdir": str(tmp_path)}},
    )
    monkeypatch.setattr("lumbergh.routers.settings.get_settings", lambda: {"defaultAgent": None})

    with pytest.raises(ProviderDisabledError):
        await sessions.reset_session("g")
    assert killed == []


def test_refused_create_touches_no_disk(monkeypatch):
    """A gated provider must fail create_session before a worktree, branch or
    directory exists, or the retry hits "Worktree path already exists"."""
    from lumbergh.models import CreateSessionRequest
    from lumbergh.routers import sessions

    resolved: list[str] = []
    monkeypatch.setattr(sessions, "get_live_sessions", dict)
    monkeypatch.setattr(sessions, "get_stored_sessions", dict)
    monkeypatch.setattr("lumbergh.routers.settings.get_settings", lambda: {"defaultAgent": None})
    monkeypatch.setattr(
        sessions,
        "_resolve_worktree_workdir",
        lambda _b: resolved.append("worktree") or ("x", None, None),
    )
    monkeypatch.setattr(
        sessions, "_resolve_direct_workdir", lambda _b: resolved.append("direct") or "x"
    )

    for mode in ("worktree", "direct"):
        with pytest.raises(ProviderDisabledError):
            sessions.create_session(
                CreateSessionRequest(
                    name="x", workdir="/nonexistent/x", mode=mode, agent_provider="agy"
                )
            )
    assert resolved == []


def test_saving_an_unchanged_gated_default_still_works(monkeypatch):
    """The settings modal always sends defaultAgent and bill.harness; a stored
    gated value (e.g. restored from the desktop) must not block every save."""
    from lumbergh.routers import settings as settings_router
    from lumbergh.routers.settings import BillSettings, SettingsUpdate, _validate_updates

    monkeypatch.setattr(
        settings_router,
        "get_settings",
        lambda: {"defaultAgent": "agy", "bill": {"harness": "gemini-cli"}},
    )
    data = _validate_updates(
        SettingsUpdate(defaultAgent="agy", bill=BillSettings(harness="gemini-cli"))
    )
    assert data["defaultAgent"] == "agy"
    assert data["bill"]["harness"] == "gemini-cli"
    # Changing TO a gated provider is still refused.
    with pytest.raises(HTTPException, match="switched off"):
        _validate_updates(SettingsUpdate(defaultAgent="gemini-cli"))
    with pytest.raises(HTTPException, match="switched off"):
        _validate_updates(SettingsUpdate(bill=BillSettings(harness="agy")))


def test_pr_review_recreate_ignores_a_drifted_default(monkeypatch):
    """A queue row without its own provider must come back as guarded Claude
    even when the global default has moved to another harness."""
    from lumbergh.routers import sessions

    monkeypatch.setattr(
        "lumbergh.routers.settings.get_settings", lambda: {"defaultAgent": "cursor"}
    )
    launch = sessions._relaunch_command({"type": "pr_review"})
    assert launch.startswith("claude --settings ")


@pytest.mark.asyncio
async def test_refused_scratch_leaves_no_orphan_repo(monkeypatch):
    """The one-click scratch session must refuse a gated default BEFORE
    creating its folder and repo, or every click leaves another orphan."""
    from lumbergh.routers import sessions

    inited: list[object] = []
    monkeypatch.setattr(sessions, "_init_repo", lambda wd: inited.append(wd))
    monkeypatch.setattr("lumbergh.routers.settings.get_settings", lambda: {"defaultAgent": "agy"})

    with pytest.raises(ProviderDisabledError):
        await sessions.create_scratch_session()
    assert inited == []


def test_forking_a_gated_session_names_the_gate(monkeypatch, tmp_path):
    """The refusal must say the provider is switched off, not pretend the
    session has no conversation to fork."""
    from lumbergh.models import CreateSessionRequest
    from lumbergh.routers import sessions

    monkeypatch.setattr(
        sessions,
        "get_stored_sessions",
        lambda: {"s": {"type": "direct", "agent_provider": "agy", "workdir": str(tmp_path)}},
    )
    with pytest.raises(ProviderDisabledError, match="switched off on this machine"):
        sessions._fork_launch_command(CreateSessionRequest(name="f", fork_from="s"))
