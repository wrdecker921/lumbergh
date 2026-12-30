"""
Agent provider registry for multi-agent support.
Maps provider keys to their launch commands and display labels.

Providers that sign in with a personal Google account (agy, gemini-cli) are OFF
unless this machine opts in with ``LUMBERGH_AGY=on`` in workstation.env (see
``workstation.setting``). The switch is per machine, deliberately not in
settings.json: settings are backed up and restorable onto another machine, and
the opt-in must never travel to one that didn't choose it (the work laptop).
"""

PROVIDERS: dict[str, dict[str, str]] = {
    "claude-code": {
        "launch": "claude --continue || claude",
        "fresh": "claude",
        "label": "Claude Code",
    },
    "cursor": {"launch": "agent --continue || agent", "fresh": "agent", "label": "Cursor"},
    "opencode": {"launch": "opencode", "label": "OpenCode"},
    "gemini-cli": {"launch": "gemini", "label": "Gemini CLI"},
    "aider": {"launch": "aider", "label": "Aider"},
    "codex": {"launch": "codex", "label": "Codex CLI"},
    "pi": {"launch": "pi", "label": "Pi"},
    # `agy --continue` starts a new conversation itself when there is none to
    # continue (checked against 1.6.5), so no `|| agy` fallback is needed.
    "agy": {"launch": "agy --continue", "fresh": "agy", "label": "Antigravity CLI"},
}

DEFAULT_PROVIDER = "claude-code"

# Signed in with the same personal Google account; one switch gates both.
_GOOGLE_GATED = frozenset({"agy", "gemini-cli"})
GATE_VARIABLE = "LUMBERGH_AGY"


class ProviderDisabledError(ValueError):
    """A provider this machine has not opted into was asked to launch."""


def is_enabled(key: str) -> bool:
    """Whether this machine may launch the provider. Absent/empty/other = off."""
    if key not in _GOOGLE_GATED:
        return True
    from lumbergh import workstation

    return workstation.setting(GATE_VARIABLE).lower() == "on"


def enabled_providers() -> dict[str, dict[str, str]]:
    """The PROVIDERS entries this machine may launch (what the settings page offers)."""
    return {key: entry for key, entry in PROVIDERS.items() if is_enabled(key)}


def require_enabled(provider: str) -> None:
    """Raise ProviderDisabledError when `provider` is gated and this machine has not opted in."""
    if provider in PROVIDERS and not is_enabled(provider):
        raise ProviderDisabledError(
            f"Provider '{provider}' is switched off on this machine. "
            f"Opt in with {GATE_VARIABLE}=on in workstation.env, or pick another provider."
        )


def get_launch_command(
    agent_provider: str | None, default_agent: str | None = None, *, fresh: bool = False
) -> str:
    """Resolve the launch command for a given provider.

    ``fresh`` asks for a command that starts a new conversation instead of resuming the
    harness's last one in that directory. Resuming is right for a human reattaching to
    their own session, and wrong for a worker: a harness keys its history on the working
    directory, so a spawn into a path some earlier worker used inherits that worker's
    conversation — and replays its stale `DELIVERED:` line as if it were fresh work.

    Args:
        agent_provider: Provider key from the session, or None to use default.
        default_agent: Global default provider from settings, or None for DEFAULT_PROVIDER.
        fresh: Start a new conversation rather than resuming the directory's last one.

    Returns:
        The shell command string to launch the agent.

    Raises:
        ProviderDisabledError: the resolved provider is gated and this machine has not
        opted in. Every launch path resolves here, so refusing loudly at this one
        point covers them all; falling back to Claude would hide the misconfig.
    """
    provider = agent_provider or default_agent or DEFAULT_PROVIDER
    require_enabled(provider)
    entry = PROVIDERS.get(provider) or PROVIDERS[DEFAULT_PROVIDER]
    return (entry.get("fresh") or entry["launch"]) if fresh else entry["launch"]
