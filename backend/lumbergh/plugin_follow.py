"""Follow signed plugin releases on a machine that only takes them (the laptop), QUA-326.

local/lb-plugin-sync keeps a checked copy of the plugin marketplace: only releases whose
<plugin>--v<version> tag is signed with the plugin key this machine trusts, forward only,
swapped in whole. On this machine Claude Code's marketplace points at that copy, so what
Claude installs from it has passed the check. Lumbergh runs the sync soon after start and
every 30 minutes, shows one line (installed version, newest checked release), and its
Update button runs Claude Code's own plugin update. It never edits Claude's configuration
files, and refuses to update while the marketplace points anywhere but the checked copy.

On when ~/.config/lumbergh/plugin-follow exists. Always off on the machine that signs
releases (it holds the plugin key) and in a dev sandbox.
"""

import asyncio
import json
import logging
import random
import shutil
import subprocess
from pathlib import Path

from lumbergh.constants import DEV_SANDBOX

logger = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[2]
SYNC = REPO / "local" / "lb-plugin-sync"
HOME = Path.home()
EVERY = 30 * 60
SPREAD = 5 * 60
FIRST_DELAY = 120


def follow_file() -> Path:
    return HOME / ".config" / "lumbergh" / "plugin-follow"


def plugin_key() -> Path:
    return HOME / ".config" / "lumbergh" / "plugin-signing"


def claude_plugins() -> Path:
    return HOME / ".claude" / "plugins"


def _setting(name: str, default: str) -> str:
    try:
        for line in follow_file().read_text().splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip() or default
    except OSError:
        pass
    return default


def plugin_name() -> str:
    return _setting("plugin", "flow")


def store() -> Path:
    return HOME / ".local" / "share" / "lumbergh" / "plugin-releases" / plugin_name()


def current() -> Path:
    return store() / "current"


def enabled() -> tuple[bool, str]:
    if DEV_SANDBOX:
        return False, "off in a dev sandbox"
    if plugin_key().exists():
        return False, "off: this is the machine that signs plugin releases"
    if not follow_file().exists():
        return False, f"off (set up {follow_file()} to follow signed releases)"
    return True, "on"


def _json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def verified() -> dict:
    """The checked copy in use: commit, tag, version, marketplace name."""
    release: dict[str, str] = {}
    try:
        for line in (current() / ".lumbergh-release").read_text().splitlines():
            key, _, value = line.partition("=")
            release[key] = value
    except OSError:
        return {}
    market = _json(current() / ".claude-plugin" / "marketplace.json")
    name = plugin_name()
    entries = [
        p for p in market.get("plugins", []) if isinstance(p, dict) and p.get("name") == name
    ]
    source = entries[0].get("source") if len(entries) == 1 else None
    version = None
    if isinstance(source, str) and source.startswith("./") and ".." not in source.split("/"):
        version = _json(current() / source / ".claude-plugin" / "plugin.json").get("version")
    return {
        "commit": release.get("commit"),
        "tag": release.get("tag"),
        "version": version,
        "marketplace": market.get("name"),
    }


def installed(marketplace: str | None) -> str | None:
    """The version Claude Code has installed (read only, from its own plugin record)."""
    if not marketplace:
        return None
    entries = _json(claude_plugins() / "installed_plugins.json").get("plugins", {})
    items = entries.get(f"{plugin_name()}@{marketplace}") if isinstance(entries, dict) else None
    if isinstance(items, dict):
        items = [items]
    for item in items or []:
        if isinstance(item, dict) and item.get("version"):
            return str(item["version"])
    return None


def points_at_copy(marketplace: str | None) -> bool:
    """Is this machine's marketplace the checked copy (and not GitHub)?"""
    if not marketplace:
        return False
    entry = _json(claude_plugins() / "known_marketplaces.json").get(marketplace)
    if not isinstance(entry, dict):
        return False
    source = entry.get("source") or {}
    if not isinstance(source, dict) or source.get("source") != "directory":
        return False
    path = source.get("path")
    if not isinstance(path, str):
        return False
    try:
        return Path(path).expanduser().resolve() in (current(), current().resolve())
    except OSError:
        return False


def status() -> dict:
    on, why = enabled()
    out: dict = {"enabled": on, "why": why, "plugin": plugin_name()}
    if not on:
        return out
    v = verified()
    have = installed(v.get("marketplace"))
    pointed = points_at_copy(v.get("marketplace"))
    out.update(
        verified=v,
        installed=have,
        pointsAtCopy=pointed,
        updateAvailable=bool(pointed and v.get("version") and v.get("version") != have),
    )
    return out


def sync() -> str:
    """Run lb-plugin-sync once; its one-line result or reason."""
    try:
        r = subprocess.run(
            [str(SYNC)],
            cwd=REPO,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return f"sync did not run: {e}"
    if r.returncode == 0:
        return r.stdout.strip()
    return (r.stderr.strip().splitlines() or [f"exit {r.returncode}"])[-1]


def _claude() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    local = HOME / ".local" / "bin" / "claude"
    return str(local) if local.exists() else None


def update() -> dict:
    """Claude Code's own plugin update, against the checked copy only."""
    on, why = enabled()
    if not on:
        return {"ok": False, "detail": why}
    v = verified()
    market = v.get("marketplace")
    if not points_at_copy(market):
        return {
            "ok": False,
            "detail": "the marketplace on this machine does not point at the checked copy",
        }
    exe = _claude()
    if not exe:
        return {"ok": False, "detail": "claude is not installed here"}
    for args in (
        [exe, "plugin", "marketplace", "update", str(market)],
        [exe, "plugin", "update", f"{plugin_name()}@{market}"],
    ):
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=180, check=False)
        except (OSError, subprocess.SubprocessError) as e:
            return {"ok": False, "detail": str(e)}
        if r.returncode != 0:
            tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or [f"exit {r.returncode}"]
            return {"ok": False, "detail": tail[0]}
    return {"ok": True, "detail": f"updated to {v.get('version')}; new sessions use it"}


async def loop() -> None:
    await asyncio.sleep(FIRST_DELAY + random.uniform(0, 30))  # noqa: S311 - spread only
    while True:
        if enabled()[0]:
            try:
                result = await asyncio.to_thread(sync)
                logger.info("plugin sync: %s", result)
            except Exception:
                logger.warning("plugin sync failed", exc_info=True)
        await asyncio.sleep(EVERY + random.uniform(-SPREAD, SPREAD))  # noqa: S311
