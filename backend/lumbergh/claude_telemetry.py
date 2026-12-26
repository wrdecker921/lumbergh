"""Claude Code's own telemetry, kept on this machine (Billy, 2026-12-24).

Claude Code can export OpenTelemetry metrics and events over OTLP http/json. Pointed at
Lumbergh (see docs-src/fork/usage-counts.md, "Claude telemetry"), every Claude session on the machine posts
here, and each metric point or event becomes one self-contained JSON line in
``CONFIG_DIR/claude-telemetry/<YYYY-MM-DD>.jsonl``: resource and common attributes folded in,
plus this machine's label (``workstation.name()``) so two machines' files merge cleanly.

Only names on an allowlist (KEPT) are written, each a number, a boolean or a short string,
and only the events in EVENTS. So two things never reach the file, whatever Claude Code sends
or adds later:

- **Who:** the email, account and organization ids and the anonymous user id. The session id
  stays: it is what joins these lines to a worklog.
- **Content:** prompt and reply text, tool inputs, parameters and output, error text, hook
  commands, raw API bodies, and any file path. Their lengths and sizes stay. Claude Code leaves
  content out by default (its OTEL_LOG_* switches are off); this is the safety net for the day
  one is switched on, above all on the work laptop.

Start-up events that describe configuration, not work (plugins loaded, managed settings
resolved), and any event not in EVENTS are dropped.

Nothing here may disturb a Claude session: a body that can't be read is answered and
dropped, and a write that fails is logged and dropped.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import TYPE_CHECKING, Any

from lumbergh import workstation
from lumbergh.constants import CONFIG_DIR

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

MAX_BODY = 2_000_000  # one export; a busy session's batch is far under this
MAX_LINES = 5_000  # per export
MAX_DAY_BYTES = 50_000_000  # per day's file: past this, the rest of the day is dropped
MAX_TEXT = 200  # a kept string is an id, a name or a label, never prose
# Identity: always removed (kept here to say so; nothing outside KEPT is written anyway).
IDENTITY = frozenset(
    {"user.email", "user.account_uuid", "user.account_id", "organization.id", "user.id"}
)
# What may be written: an allowlist, so a name Claude Code adds later (an error text, a hook
# command, a plugin's own event) stays out until someone looks at it and adds it here.
KEPT = frozenset(
    {
        # who and where, without identity
        "session.id",
        "terminal.type",
        "anthropic.plan",
        "anthropic.provider",
        "service.name",
        "service.version",
        "os.type",
        "os.version",
        "host.arch",
        "start_type",
        # model and cost
        "model",
        "canonical_model",
        "effort",
        "speed",
        "query_source",
        "type",
        "cost_usd",
        "cost_usd_micros",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_creation_tokens",
        "cache_creation_5m_tokens",
        "cache_creation_1h_tokens",
        "cache_outcome",
        "cache_ttl",
        "context_window_size",
        # timings and joins
        "duration_ms",
        "ttft_ms",
        "event.timestamp",
        "event.sequence",
        "prompt.id",
        "request_id",
        "client_request_id",
        "message.uuid",
        "tool_use_id",
        # tools, by name and size only
        "tool_name",
        "tool_source",
        "success",
        "decision",
        "source",
        "permission_mode",
        "tool_input_size_bytes",
        "tool_result_size_bytes",
        # what was said, by length only
        "prompt_length",
        "response_length",
        # API errors, by kind only
        "status_code",
        "attempt",
        # skills and slash commands, by name only (Claude Code says "custom" or
        # "custom_skill" for the user's own unless OTEL_LOG_TOOL_DETAILS is on, except on
        # api_request, which names the skill in use)
        "skill.name",
        "skill.source",
        "invocation_trigger",
        "command_name",
        "command_source",
    }
)
METRICS = frozenset(
    "claude_code." + n
    for n in (
        "session.count",
        "cost.usage",
        "token.usage",
        "active_time.total",
        "lines_of_code.count",
        "commit.count",
        "pull_request.count",
        "code_edit_tool.decision",
    )
)
EVENTS = frozenset(
    {
        "skill_activated",
        "user_prompt",
        "assistant_response",
        "tool_decision",
        "tool_result",
        "api_request",
        "api_error",
    }
)

_lock = threading.Lock()
_full_day = [""]


def folder() -> Path:
    return CONFIG_DIR / "claude-telemetry"


def _value(v: Any) -> Any:
    """An OTLP scalar as plain JSON: a number, a boolean or a short string. Anything else
    (arrays, nested lists, long text) is not kept."""
    if not isinstance(v, dict) or len(v) != 1:
        return None
    kind, raw = next(iter(v.items()))
    if kind == "intValue":
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None
    if kind == "doubleValue" and isinstance(raw, (int, float)):
        return raw
    if kind == "boolValue" and isinstance(raw, bool):
        return raw
    if kind == "stringValue" and isinstance(raw, str) and len(raw) <= MAX_TEXT:
        return raw
    return None


def _attrs(items: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for a in items if isinstance(items, list) else []:
        if isinstance(a, dict) and a.get("key") in KEPT:
            value = _value(a.get("value"))
            if value is not None:
                out[a["key"]] = value
    return out


def _ns_to_s(ns: Any) -> float | None:
    try:
        return int(ns) / 1e9
    except (TypeError, ValueError):
        return None


def _number(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _list(v: Any) -> list:
    return v if isinstance(v, list) else []


def _dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def metric_lines(body: dict) -> list[dict]:
    """One line per data point of a known metric, at most MAX_LINES."""
    lines: list[dict] = []
    for rm in _list(body.get("resourceMetrics")):
        resource = _attrs(_dict(_dict(rm).get("resource")).get("attributes"))
        for sm in _list(_dict(rm).get("scopeMetrics")):
            for m in _list(_dict(sm).get("metrics")):
                m = _dict(m)
                name = m.get("name")
                if name not in METRICS:
                    continue
                unit = m.get("unit")
                unit = unit if isinstance(unit, str) and len(unit) <= 20 else None
                for kind in ("sum", "gauge"):
                    data = _dict(m.get(kind))
                    for dp in _list(data.get("dataPoints")):
                        if len(lines) >= MAX_LINES:
                            return lines
                        try:
                            lines.append(
                                {
                                    **resource,
                                    **_attrs(dp.get("attributes")),
                                    "kind": "metric",
                                    "name": name,
                                    "unit": unit,
                                    "value": _number(dp.get("asDouble", dp.get("asInt"))),
                                    "temporality": _int(data.get("aggregationTemporality")),
                                    "start": _ns_to_s(dp.get("startTimeUnixNano")),
                                    "at": _ns_to_s(dp.get("timeUnixNano")),
                                }
                            )
                        except Exception:
                            logger.debug("skipped a Claude telemetry point", exc_info=True)
    return lines


def event_lines(body: dict) -> list[dict]:
    """One line per known event, at most MAX_LINES. The record's body is never read: it can
    be the prompt itself."""
    lines: list[dict] = []
    for rl in _list(body.get("resourceLogs")):
        resource = _attrs(_dict(_dict(rl).get("resource")).get("attributes"))
        for sl in _list(_dict(rl).get("scopeLogs")):
            for record in _list(_dict(sl).get("logRecords")):
                if len(lines) >= MAX_LINES:
                    return lines
                try:
                    items = _list(record.get("attributes"))
                    raw = next(
                        (a.get("value") for a in items if _dict(a).get("key") == "event.name"),
                        None,
                    )
                    name = _value(raw)
                    if name not in EVENTS:
                        continue
                    lines.append(
                        {
                            **resource,
                            **_attrs(items),
                            "kind": "event",
                            "name": name,
                            "at": _ns_to_s(record.get("timeUnixNano"))
                            or _ns_to_s(record.get("observedTimeUnixNano")),
                        }
                    )
                except Exception:
                    logger.debug("skipped a Claude telemetry record", exc_info=True)
    return lines


def store(lines: list[dict]) -> int:
    """Append lines to today's file (UTC). Returns how many were written."""
    if not lines:
        return 0
    machine = workstation.name()
    day = time.strftime("%Y-%m-%d", time.gmtime())
    text = "".join(
        json.dumps({**line, "machine": machine}, separators=(",", ":"), default=str) + "\n"
        for line in lines
    )
    with _lock:
        path = folder() / f"{day}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        size = path.stat().st_size if path.exists() else 0
        if size + len(text) > MAX_DAY_BYTES:
            if _full_day[0] != day:  # said once a day, not on every export after
                _full_day[0] = day
                logger.warning("Claude telemetry: today's file is full; dropping the rest of today")
            return 0
        with path.open("a", encoding="utf-8") as f:
            f.write(text)
    return len(lines)


def take(kind: str, raw: bytes) -> int:
    """One export from Claude Code: ``kind`` is "metrics" or "logs". Never raises."""
    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            return 0
        lines = metric_lines(body) if kind == "metrics" else event_lines(body)
        return store(lines)
    except Exception:
        logger.warning("dropped a Claude telemetry export it could not store", exc_info=True)
        return 0
