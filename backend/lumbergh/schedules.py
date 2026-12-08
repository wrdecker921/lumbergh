"""Work a Claude session has scheduled for itself, seen through its hooks.

A session that is asked to "check back later" (a soak) schedules it with Claude Code's
own tools: CronCreate (a cron job, recurring or one-shot) or ScheduleWakeup (a /loop
wake-up). Those live only inside that Claude process, so restarting it silently cancels
them. lb-hook forwards those tool calls; this module keeps a small per-session record so
the dashboard can show a clock and the restart buttons can skip or ask first.

Deliberately simple, not perfect. It sees only what a hooked session schedules after the
hooks were on; it does not see background shells, Monitors, or anything typed into a
terminal by hand. A one-shot job is forgotten when its prompt comes back as the session's
next prompt, or after a week; a recurring one after Claude Code's own 30-day limit; a loop
wake-up a few minutes after it was due unless the loop schedules the next one.

Kept in memory and, once load() has been called, in CONFIG_DIR/schedules.json.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

RECURRING_DAYS = 30
ONE_SHOT_DAYS = 7
LOOP_GRACE_SECONDS = 300
PROMPT_CHARS = 120

_entries: dict[str, list[dict]] = {}
_lock = threading.RLock()
_path: Path | None = None


def load(path: Path | None = None) -> None:
    global _path
    if path is None:
        from lumbergh.constants import CONFIG_DIR

        path = CONFIG_DIR / "schedules.json"
    _path = path
    try:
        data = json.loads(path.read_text())
        loaded = {
            str(k): [
                e
                for e in v
                if isinstance(e, dict)
                and isinstance(e.get("expires"), int | float)
                and e.get("kind") in ("cron", "loop")
            ]
            for k, v in data.items()
            if isinstance(v, list)
        }
    except (OSError, ValueError, TypeError, AttributeError):
        return
    with _lock:
        _entries.update(loaded)


def _save() -> None:
    if _path is None:
        return
    try:
        tmp = _path.with_suffix(".tmp")
        tmp.write_text(json.dumps(_entries))
        tmp.replace(_path)
    except OSError:
        pass


def _short(text: object) -> str:
    return " ".join(str(text or "").split())[:PROMPT_CHARS]


def _job_id(response: object) -> str | None:
    """CronCreate's job id, from its result (a dict with an id, or text mentioning it)."""
    if isinstance(response, dict):
        for key in ("id", "job_id", "jobId"):
            if response.get(key):
                return str(response[key])
        response = json.dumps(response)
    text = str(response or "")
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return _job_id(data) if any(data.get(k) for k in ("id", "job_id", "jobId")) else None
    except ValueError:
        pass
    m = re.search(r"\b(?:id|ID)\b[\s\"':=]{0,6}([A-Za-z0-9_-]{4,})", text)
    return m.group(1) if m else None


def record_tool(name: str, tool: str, tool_input: dict, response: object = None) -> bool:
    """Apply one scheduling tool call; True if the record changed."""
    now = time.time()
    with _lock:
        jobs = _entries.setdefault(name, [])
        before = list(jobs)
        if tool == "CronCreate":
            recurring = tool_input.get("recurring", True) is not False
            days = RECURRING_DAYS if recurring else ONE_SHOT_DAYS
            jobs.append(
                {
                    "kind": "cron",
                    "id": _job_id(response),
                    "cron": _short(tool_input.get("cron")),
                    "recurring": recurring,
                    "prompt": _short(tool_input.get("prompt")),
                    "at": now,
                    "expires": now + days * 86400,
                }
            )
        elif tool == "CronDelete":
            gone = str(tool_input.get("id") or tool_input.get("job_id") or "")
            jobs[:] = [j for j in jobs if not (j["kind"] == "cron" and j.get("id") == gone)]
        elif tool == "ScheduleWakeup":
            jobs[:] = [j for j in jobs if j["kind"] != "loop"]
            if not tool_input.get("stop"):
                try:
                    delay = float(tool_input.get("delaySeconds") or 0)
                except (TypeError, ValueError):
                    delay = 3600.0
                jobs.append(
                    {
                        "kind": "loop",
                        "reason": _short(tool_input.get("reason")),
                        "prompt": _short(tool_input.get("prompt")),
                        "at": now,
                        "expires": now + delay + LOOP_GRACE_SECONDS,
                    }
                )
        if not jobs:
            _entries.pop(name, None)
        changed = jobs != before
        if changed:
            _save()
        return changed


def on_prompt(name: str, prompt: str) -> None:
    """A prompt arrived: a one-shot job whose prompt this is has just fired."""
    text = _short(prompt)
    if not text:
        return
    with _lock:
        jobs = _entries.get(name, [])
        keep = [
            j
            for j in jobs
            if j["kind"] != "cron"
            or j.get("recurring", True)
            or not j.get("prompt")  # an empty prompt must not match every prompt
            or not text.startswith(str(j["prompt"])[:60])
        ]
        if len(keep) != len(jobs):
            if keep:
                _entries[name] = keep
            else:
                _entries.pop(name, None)
            _save()


def clear(name: str) -> None:
    """A new or ended Claude process holds no scheduled work."""
    with _lock:
        if _entries.pop(name, None) is not None:
            _save()


def active(name: str) -> list[dict]:
    now = time.time()
    with _lock:
        return [j for j in _entries.get(name, []) if j["expires"] > now]


def describe(job: dict) -> str:
    if job["kind"] == "loop":
        due = max(0, int((job["expires"] - LOOP_GRACE_SECONDS - time.time()) / 60))
        return f"loop wake-up in ~{due} min: {job.get('reason') or job.get('prompt')}"
    kind = "recurring" if job.get("recurring") else "one-shot"
    return f"{kind} cron {job.get('cron')}: {job.get('prompt')}"


def summary(name: str) -> list[str]:
    return [describe(j) for j in active(name)]


def reset() -> None:
    """Forget everything and stop saving (tests)."""
    global _path
    with _lock:
        _entries.clear()
        _path = None
