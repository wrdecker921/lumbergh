"""agy (Antigravity CLI) and gemini-cli are ordinary providers on every machine.

QUA-341 removed the per-machine LUMBERGH_AGY switch from ship/2026-12-30-2: keeping a
personal Google account off a particular machine is the user's job, not Lumbergh's.
These tests pin what stayed from that ship — the agy registry entry and the launch
paths that resolve their command before doing any work — and that no environment
line is needed to be offered or launched.
"""

import pytest
from fastapi import HTTPException

from lumbergh.providers import PROVIDERS, get_launch_command


@pytest.fixture(autouse=True)
def _no_machine_switch(monkeypatch):
    """Tests here run without the old switch set; the leftover tests below set it
    back (as an environment variable and as a workstation.env line) to show that
    neither changes anything."""
    monkeypatch.delenv("LUMBERGH_AGY", raising=False)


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


# Offered and launchable everywhere, no workstation.env line needed


def test_agy_and_gemini_launch_with_no_switch_set():
    assert get_launch_command("agy") == "agy --continue"
    assert get_launch_command("agy", fresh=True) == "agy"
    assert get_launch_command("gemini-cli") == "gemini"


def test_a_leftover_switch_variable_changes_nothing(monkeypatch):
    # Machines that opted in during the gated week may still carry the line.
    for leftover in ("on", "off", ""):
        monkeypatch.setenv("LUMBERGH_AGY", leftover)
        assert get_launch_command("agy") == "agy --continue"


def test_a_leftover_workstation_env_line_changes_nothing(monkeypatch, tmp_path):
    # The desktop's workstation.env carried LUMBERGH_AGY=on — the case the
    # docs promise is now inert.
    from lumbergh import workstation

    (tmp_path / "workstation.env").write_text("LUMBERGH_AGY=on\n")
    monkeypatch.setattr(workstation, "CONFIG_DIR", tmp_path)
    workstation.setting.cache_clear()
    try:
        assert get_launch_command("agy") == "agy --continue"
        assert get_launch_command("gemini-cli") == "gemini"
    finally:
        workstation.setting.cache_clear()


@pytest.mark.asyncio
async def test_settings_offer_every_provider():
    from lumbergh.routers.settings import read_settings

    offered = (await read_settings())["agentProviders"]
    assert offered is PROVIDERS
    assert "agy" in offered
    assert "gemini-cli" in offered


def test_unknown_providers_still_fall_back_to_claude():
    assert get_launch_command("no-such-agent") == PROVIDERS["claude-code"]["launch"]


# Settings endpoints


def test_settings_updates_accept_agy_and_gemini():
    from lumbergh.routers.settings import BillSettings, SettingsUpdate, _validate_updates

    assert _validate_updates(SettingsUpdate(defaultAgent="agy"))["defaultAgent"] == "agy"
    data = _validate_updates(SettingsUpdate(bill=BillSettings(harness="gemini-cli")))
    assert data["bill"]["harness"] == "gemini-cli"


def test_settings_updates_still_reject_an_unknown_provider():
    from lumbergh.routers.settings import BillSettings, SettingsUpdate, _validate_updates

    with pytest.raises(HTTPException, match="Unknown agent provider"):
        _validate_updates(SettingsUpdate(defaultAgent="no-such-agent"))
    with pytest.raises(HTTPException, match="Unknown agent provider"):
        _validate_updates(SettingsUpdate(bill=BillSettings(harness="no-such-agent")))


# Forking


def test_agy_fork_is_refused_only_for_want_of_a_template():
    from lumbergh.fork import fork_launch_command

    # agy has no fork template yet; claude does. Neither answer depends on a switch.
    assert fork_launch_command("agy", "abc123") is None
    assert fork_launch_command("claude-code", "abc123") is not None


# Recreate after a reboot (kept from ship/2026-12-30-2)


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
    # The pre-ship copy dropped the provider and always started Claude.
    from lumbergh.routers import sessions

    sessions.recreate_tmux_session("c", tmp_path, {"type": "direct", "agent_provider": "cursor"})
    assert launched == [("c", PROVIDERS["cursor"]["launch"])]


def test_recreate_launches_agy(launched, tmp_path):
    from lumbergh.routers import sessions

    sessions.recreate_tmux_session("a", tmp_path, {"type": "direct", "agent_provider": "agy"})
    assert launched == [("a", "agy --continue")]


@pytest.mark.asyncio
async def test_the_boot_path_logs_and_skips_a_session_the_guard_refuses(
    tmp_path, monkeypatch, caplog
):
    """End to end through SessionManager.register_client: a queue-guard refusal
    becomes the ValueError its callers already treat as "this session cannot
    come back", with the reason logged — never a silent relaunch as something
    else. (The real refusal left on this path is the PR queue guard.)"""
    from lumbergh import review
    from lumbergh import session_manager as sm

    class _LostPty:
        def __init__(self, name):
            self.name = name
            self.cols = self.rows = 0

        def spawn(self):
            raise ValueError("no tmux session")

    def _guard_refuses(_launch):
        raise review.ReviewError("the PR queue guard refused")

    monkeypatch.setattr(sm, "TmuxPtySession", _LostPty)
    monkeypatch.setattr(
        "lumbergh.routers.sessions.get_stored_sessions",
        lambda: {"a": {"type": "pr_review", "workdir": str(tmp_path)}},
    )
    monkeypatch.setattr("lumbergh.routers.settings.get_settings", lambda: {"defaultAgent": None})
    monkeypatch.setattr("lumbergh.review_queue.guarded", _guard_refuses)
    created: list[str] = []
    monkeypatch.setattr(
        "lumbergh.routers.sessions.create_tmux_session",
        lambda _name, _workdir, launch_command=None: created.append(launch_command),
    )

    manager = sm.SessionManager()
    with pytest.raises(ValueError, match="guard refused"):
        await manager.register_client("a", object())

    assert created == []  # not relaunched as anything, least of all an unguarded agent
    assert any("Not recreating 'a'" in r.message for r in caplog.records)


def test_pr_review_recreate_ignores_a_drifted_default(monkeypatch):
    """A queue row without its own provider must come back as guarded Claude
    even when the global default has moved to another harness."""
    from lumbergh.routers import sessions

    monkeypatch.setattr(
        "lumbergh.routers.settings.get_settings", lambda: {"defaultAgent": "cursor"}
    )
    launch = sessions._relaunch_command({"type": "pr_review"})
    assert launch.startswith("claude --settings ")


# The restart detector and the PR-opinion guard know the new binaries


def test_agy_remote_control_flag_counts_as_remote():
    from lumbergh.agent_restart import REMOTE_ARGS

    assert "--remote-control" in REMOTE_ARGS


def test_the_pr_opinion_guard_watches_agy_and_gemini():
    from lumbergh.hooks.pr_opinion_guard import SENDS

    assert "agy" in SENDS
    assert "gemini" in SENDS


# A launch refusal must cost nothing (kept from ship/2026-12-30-2; the refusals
# left are the fork dead-end and the PR queue guard, so a stub stands in here)


class _RefusedError(Exception):
    pass


def _raise(*_a, **_k):
    raise _RefusedError


@pytest.mark.asyncio
async def test_reset_resolves_the_relaunch_before_killing_anything(monkeypatch, tmp_path):
    """A refused relaunch must leave the running session untouched, not a bare shell."""
    from lumbergh.routers import sessions

    killed: list[list[str]] = []
    monkeypatch.setattr(sessions.subprocess, "run", lambda cmd, **_k: killed.append(cmd))
    monkeypatch.setattr(sessions, "get_live_sessions", lambda: {"g": {}})
    monkeypatch.setattr(
        sessions,
        "get_stored_sessions",
        lambda: {"g": {"type": "direct", "agent_provider": "agy", "workdir": str(tmp_path)}},
    )
    monkeypatch.setattr(sessions, "_relaunch_command", _raise)

    with pytest.raises(_RefusedError):
        await sessions.reset_session("g")
    assert killed == []


def test_create_resolves_the_launch_before_touching_disk(monkeypatch):
    """A refused launch must fail create_session before a worktree, branch or
    directory exists, or the retry hits "Worktree path already exists"."""
    from lumbergh.models import CreateSessionRequest
    from lumbergh.routers import sessions

    resolved: list[str] = []
    monkeypatch.setattr(sessions, "get_live_sessions", dict)
    monkeypatch.setattr(sessions, "get_stored_sessions", dict)
    monkeypatch.setattr(sessions, "_resolve_launch_command", _raise)
    monkeypatch.setattr(
        sessions,
        "_resolve_worktree_workdir",
        lambda _b: resolved.append("worktree") or ("x", None, None),
    )
    monkeypatch.setattr(
        sessions, "_resolve_direct_workdir", lambda _b: resolved.append("direct") or "x"
    )

    for mode in ("worktree", "direct"):
        with pytest.raises(_RefusedError):
            sessions.create_session(
                CreateSessionRequest(
                    name="x", workdir="/nonexistent/x", mode=mode, agent_provider="agy"
                )
            )
    assert resolved == []


def test_create_resolves_a_refused_fork_before_touching_disk(monkeypatch, tmp_path):
    """The real refusal left in create_session is the fork branch: a source with
    no conversation to fork must 400 before a worktree, branch or directory
    exists. (Neon's review: the stubbed-resolver test above would not catch the
    fork branch moving back below the disk work.)"""
    from lumbergh.models import CreateSessionRequest
    from lumbergh.routers import sessions

    resolved: list[str] = []
    monkeypatch.setattr(sessions, "get_live_sessions", dict)
    monkeypatch.setattr(
        sessions,
        "get_stored_sessions",
        lambda: {"s": {"type": "direct", "workdir": str(tmp_path)}},
    )
    monkeypatch.setattr("lumbergh.fork.claude_session_id", lambda *_a: None)
    monkeypatch.setattr(
        sessions,
        "_resolve_worktree_workdir",
        lambda _b: resolved.append("worktree") or ("x", None, None),
    )
    monkeypatch.setattr(
        sessions, "_resolve_direct_workdir", lambda _b: resolved.append("direct") or "x"
    )

    for mode in ("worktree", "direct"):
        with pytest.raises(HTTPException, match="no conversation to fork"):
            sessions.create_session(
                CreateSessionRequest(name="x", workdir="/nonexistent/x", mode=mode, fork_from="s")
            )
    assert resolved == []


@pytest.mark.asyncio
async def test_scratch_resolves_the_launch_before_creating_its_repo(monkeypatch):
    """The one-click scratch session must refuse BEFORE creating its folder and
    repo, or every click leaves another orphan."""
    from lumbergh.routers import sessions

    inited: list[object] = []
    monkeypatch.setattr(sessions, "_init_repo", lambda wd: inited.append(wd))
    monkeypatch.setattr(sessions, "_resolve_launch_command", _raise)

    with pytest.raises(_RefusedError):
        await sessions.create_scratch_session()
    assert inited == []
