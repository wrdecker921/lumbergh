"""Numbers from Claude Code's own session files, where its telemetry goes elsewhere (QUA-313).

    python -m lumbergh.session_numbers        # or local/lb-session-numbers

On a machine whose Claude telemetry is not kept by this Lumbergh (the work laptop sends it to
its own collector, which is left exactly as it is), the session files Claude Code already keeps
under ``~/.claude/projects/`` still say how much was used. This reads them and writes numbers
only, one JSON line per API request, tool use and skill, into
``CONFIG_DIR/session-numbers/<YYYY-MM-DD>.jsonl`` (by the request's UTC day). The log send
carries the finished days into a folder of their own on the desktop, apart from real telemetry.
It works the same on the desktop, so the two machines' numbers can be set side by side.

Every line is built from an allowlist, never copied, and every name in it has a fixed shape:
a session id is a uuid, a request id a ``req_...`` (or a ``msg_...`` where a provider gives no
request id), a model a ``claude-...`` name (else "other_model"), a tool one of Claude Code's own
(every MCP tool is "mcp_tool", anything else "other_tool"), and a skill a short plain name that
passes the log send's customer-data and hold-words check, else "held_skill" (the send runs
the secret scanner over the names again before any goes). So no
prompt or reply text, tool input or output, file path, folder, repo, branch or machine name
ever leaves a session file, and the session files themselves are never copied or sent. Only
``~/.claude/projects/`` is read, never following a link; nothing there is written. Claude
Code's telemetry settings are not read or touched.

Cost is worked out from ``model_prices.json`` and marked "derived" only where it can be: a
model without every price there, a fast-mode request, paid server tools (web search) or cache
writes without their 5-minute/1-hour split are marked "unknown", never guessed.

Requests count once by request id (the line with the most output, which holds the final usage,
under the session that first had it), tool uses once by tool use id, so a resumed session's
copied history adds nothing. Each run reads the files changed since the start of the first day
to build: the day after the last one built, at most MAX_DAYS back, else the last DAYS days. A
day is merged with what was written before, by request and tool use id, so it never loses a
line (a deleted transcript, a file not read this time).
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from lumbergh import log_carry
from lumbergh.constants import CONFIG_DIR

DAYS = 14  # days rebuilt on a first run
MAX_DAYS = 90  # how far back a later run reaches, to the day after the last one built
PRICES = Path(__file__).with_name("model_prices.json")
MAX_FILE = 200 * 1024 * 1024  # a session file bigger than this is left out
MAX_LINE = 2 * 1024 * 1024

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
REQUEST_ID = re.compile(r"(?:req|msg)_(?:bdrk_|vrtx_)?[A-Za-z0-9]{8,60}")
TOOL_USE_ID = re.compile(r"(?:toolu|srvtoolu)_(?:bdrk_|vrtx_)?[A-Za-z0-9]{8,60}")
# Claude's own model families only: a gateway alias ("claude-<company>-...") is "other_model".
MODEL = re.compile(
    r"claude-(?:opus|sonnet|haiku|fable|mythos)(?:-\d{1,2}){1,3}(?:-\d{8})?"
    r"|claude-\d(?:-\d)?-(?:opus|sonnet|haiku)(?:-\d{8})?"
)
SKILL = re.compile(r"[a-z0-9][a-z0-9_-]{0,40}(?::[a-z0-9][a-z0-9_-]{0,40})?")
# Claude Code's own tools: any other name is "other_tool", every MCP tool "mcp_tool".
TOOLS = frozenset(
    {
        "Agent", "AskUserQuestion", "Bash", "BashOutput", "Edit", "EnterPlanMode", "EnterWorktree",
        "ExitPlanMode", "ExitWorktree", "Glob", "Grep", "KillShell", "ListAgents", "Monitor",
        "MultiEdit", "NotebookEdit", "Poll", "Read", "REPL", "SendMessage", "SendUserFile",
        "Skill", "Task", "TaskCreate", "TaskGet", "TaskList", "TaskOutput", "TaskStop",
        "TaskUpdate", "TodoWrite", "ToolSearch", "WebFetch", "WebSearch", "Workflow", "Write",
    }
)  # fmt: skip


def source() -> Path:
    """The only place this reads: Claude Code's own session files."""
    return Path.home() / ".claude" / "projects"


def out_dir() -> Path:
    return CONFIG_DIR / "session-numbers"


def prices() -> dict[str, dict[str, float]]:
    """Per model, US dollars per million tokens: input, output, cache_read, cache_write_5m,
    cache_write_1h. A model missing any of them has no price."""
    doc = json.loads(PRICES.read_text())
    keys = ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h")
    return {
        m: p
        for m, p in doc.get("models", {}).items()
        if isinstance(p, dict) and all(isinstance(p.get(k), (int, float)) for k in keys)
    }


def _int(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _tokens(u: dict) -> tuple[dict[str, int], bool]:
    """The five token counts, and whether the cache writes came split by kind."""
    cc_raw = u.get("cache_creation")
    cc: dict = cc_raw if isinstance(cc_raw, dict) else {}
    w5, w1 = _int(cc.get("ephemeral_5m_input_tokens")), _int(cc.get("ephemeral_1h_input_tokens"))
    total = _int(u.get("cache_creation_input_tokens"))
    split = (bool(w5 or w1) and w5 + w1 == total) or total == 0
    if not split:
        w5, w1 = total, 0  # counted, but its price is not known
    tokens = {
        "input_tokens": _int(u.get("input_tokens")),
        "output_tokens": _int(u.get("output_tokens")),
        "cache_read_tokens": _int(u.get("cache_read_input_tokens")),
        "cache_write_5m_tokens": w5,
        "cache_write_1h_tokens": w1,
    }
    return tokens, split


def _cost(model: str, u: dict, t: dict, split: bool, table: dict) -> float | None:
    """The cost at list price, or None where it cannot be known from these numbers."""
    p = table.get(model)
    speed = u.get("speed")
    stu_raw = u.get("server_tool_use")
    stu: dict = stu_raw if isinstance(stu_raw, dict) else {}
    paid_tools = any(_int(v) for v in stu.values())
    geo = u.get("inference_geo")
    plain_geo = geo in (None, "", "not_available", "global")
    if not p or not split or paid_tools or speed not in (None, "standard") or not plain_geo:
        return None
    return round(
        (
            t["input_tokens"] * p["input"]
            + t["output_tokens"] * p["output"]
            + t["cache_read_tokens"] * p["cache_read"]
            + t["cache_write_5m_tokens"] * p["cache_write_5m"]
            + t["cache_write_1h_tokens"] * p["cache_write_1h"]
        )
        / 1e6,
        6,
    )


def _at(stamp: object) -> float | None:
    if not isinstance(stamp, str):
        return None
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except ValueError:
        return None


def _match(pattern: re.Pattern, v: object) -> str | None:
    return v if isinstance(v, str) and pattern.fullmatch(v) else None


class NoSessionsError(Exception):
    """Claude's session folder is missing or a link: nothing read, nothing marked built."""


def _files(root: Path, since: float) -> tuple[list[Path], int, int]:
    """The session files changed since ``since``, how many were too big to read, and how
    many files or folders could not be looked at."""
    if root.is_symlink() or not root.is_dir():
        raise NoSessionsError(f"{root.name} is missing or not a plain folder")
    out = []
    big = 0
    unseen: list[OSError] = []
    for dirpath, dirnames, filenames in os.walk(root, onerror=unseen.append):  # no links
        dirnames[:] = [d for d in dirnames if not (Path(dirpath) / d).is_symlink()]
        for name in filenames:
            f = Path(dirpath) / name
            try:
                if name.endswith(".jsonl") and not f.is_symlink() and f.is_file():
                    st = f.stat()
                    if st.st_mtime >= since and st.st_size <= MAX_FILE:
                        out.append(f)
                    elif st.st_mtime >= since:
                        big += 1
            except OSError:
                unseen.append(OSError(name))
    return sorted(out), big, len(unseen)


class _Seen:
    """What the session files say, kept to numbers and names of fixed shapes."""

    def __init__(self) -> None:
        self.requests: dict[str, dict] = {}
        self.tools: dict[str, dict] = {}
        self.skipped = 0  # lines with usage but no id of a known shape

    def line(self, d: dict, home: str) -> None:
        """``home``: the session the file belongs to (its name), so a copied history in a
        resumed session's file never takes a request from the session that made it."""
        msg_raw = d.get("message")
        msg: dict = msg_raw if isinstance(msg_raw, dict) else {}
        sid, at = _match(UUID, d.get("sessionId")), _at(d.get("timestamp"))
        rid = _match(REQUEST_ID, d.get("requestId")) or _match(REQUEST_ID, msg.get("id"))
        usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else None
        if msg.get("model") == "<synthetic>":
            return  # Claude Code's own stand-in message (an error, a cut-off): no API call
        if not (rid and sid and at):
            self.skipped += usage is not None
            return
        if usage is not None:
            old = self.requests.get(rid)
            out = _int(usage.get("output_tokens"))
            native = sid == home
            owner = sid if (old is None or (native and not old["native"])) else old["sid"]
            if old is None or out > old["out"] or (native and not old["native"]):
                self.requests[rid] = {
                    "sid": owner,
                    "native": native or (old["native"] if old else False),
                    "at": old["at"] if old else at,
                    "model": _match(MODEL, msg.get("model")) or "other_model",
                    "usage": usage,
                    "out": out,
                }
        content_raw = msg.get("content")
        content: list = content_raw if isinstance(content_raw, list) else []
        for b in content:
            if not isinstance(b, dict) or b.get("type") != "tool_use":
                continue
            tid = _match(TOOL_USE_ID, b.get("id"))
            known = self.tools.get(tid) if tid else None
            if tid and (known is None or (sid == home and known["sid"] != home)):
                name = b.get("name")
                inp_raw = b.get("input")
                inp: dict = inp_raw if isinstance(inp_raw, dict) else {}
                self.tools[tid] = {
                    "sid": sid,
                    "rid": rid,
                    "at": at,
                    "name": name,
                    "skill": inp.get("skill") if name == "Skill" else None,  # nothing else kept
                }


def collect(
    root: Path, since: float, words: list[str]
) -> tuple[dict[str, list[dict]], int, int, int]:
    """Lines per UTC day from the session files changed since ``since``, how many files could
    not be read, how many were too big, and how many usage lines were left out."""
    seen = _Seen()
    bad = 0
    files, big, unseen = _files(root, since)
    bad += unseen
    for f in files:
        try:
            with f.open(encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    if '"assistant"' not in raw:
                        continue
                    if len(raw) > MAX_LINE:
                        # too long to read; said only if it is an assistant line
                        seen.skipped += '"type":"assistant"' in raw.replace(" ", "")[:400]
                        continue
                    try:
                        d = json.loads(raw)
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(d, dict) and d.get("type") == "assistant":
                        seen.line(d, f.stem)
        except OSError:  # gone or unreadable since it was listed: the rest still count
            bad += 1
    return _lines(seen, words), bad, big, seen.skipped


def _tool_name(name: object) -> str:
    if isinstance(name, str) and name.startswith("mcp__"):
        return "mcp_tool"
    return name if isinstance(name, str) and name in TOOLS else "other_tool"


def _skill(name: object, words: list[str]) -> str:
    """A skill's name, or "held_skill". With no hold words at all, every name is held: on a
    work machine a skill can be named after a customer or a project."""
    if not words or not isinstance(name, str) or not SKILL.fullmatch(name):
        return "held_skill"
    if log_carry.flag(json.dumps({"skill": name}), words):
        return "held_skill"
    return name


def _lines(seen: _Seen, words: list[str]) -> dict[str, list[dict]]:
    table = prices()
    days: dict[str, list[dict]] = {}

    def add(at: float, line: dict) -> None:
        day = datetime.fromtimestamp(at, UTC).date().isoformat()
        days.setdefault(day, []).append({**line, "at": round(at, 3), "source": "session-files"})

    for rid, r in seen.requests.items():
        t, split = _tokens(r["usage"])
        cost = _cost(r["model"], r["usage"], t, split, table)
        add(
            r["at"],
            {
                "kind": "request",
                "session.id": r["sid"],
                "request.id": rid,
                "model": r["model"],
                **t,
                "cost_usd": cost,
                "cost": "derived" if cost is not None else "unknown",
            },
        )
    for tid, u in seen.tools.items():
        name = _tool_name(u["name"])
        add(
            u["at"],
            {
                "kind": "tool",
                "session.id": u["sid"],
                "request.id": u["rid"],
                "tool_use.id": tid,
                "tool": name,
            },
        )
        if name == "Skill":
            add(
                u["at"],
                {
                    "kind": "skill",
                    "session.id": u["sid"],
                    "tool_use.id": tid,
                    "skill": _skill(u["skill"], words),
                },
            )
    return days


def _key(x: dict) -> tuple:
    return (
        x.get("kind"),
        x.get("request.id") if x.get("kind") == "request" else x.get("tool_use.id"),
    )


def _old_lines(path: Path) -> list[dict]:
    try:
        text = path.read_text()
    except FileNotFoundError:
        return []
    out = []
    for line in text.splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if isinstance(x, dict):
            out.append(x)
    return out


def write(days: dict[str, list[dict]]) -> list[str]:
    """Each day merged with what it had, by request and tool use id: it never loses a line."""
    out = out_dir()
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    for day, lines in days.items():
        merged = {_key(x): x for x in _old_lines(out / f"{day}.jsonl")}
        for x in lines:  # a request seen again only in a cut-short copy keeps its fuller line
            old = merged.get(_key(x))
            if (
                old
                and x.get("kind") == "request"
                and _int(old.get("output_tokens")) > _int(x.get("output_tokens"))
            ):
                continue
            if old and old.get("session.id"):  # the session first written keeps it
                x = {**x, "session.id": old["session.id"]}
            merged[_key(x)] = x
        ordered = sorted(
            merged.values(),
            key=lambda x: (x.get("at", 0), str(x.get("kind")), str(_key(x)[1])),
        )
        body = "".join(json.dumps(x, separators=(",", ":")) + "\n" for x in ordered)
        log_carry._write(out / f"{day}.jsonl", body)
    return sorted(days)


def built_through() -> str | None:
    """The last day known to be built whole, or None."""
    try:
        return date.fromisoformat(_built_mark().read_text().strip()).isoformat()
    except (OSError, ValueError):
        return None


def _built_mark() -> Path:
    return out_dir() / ".built-through"


def _first_day(today: date) -> date:
    """The day after the last one built (at most MAX_DAYS back), else the last DAYS days."""
    try:
        last = date.fromisoformat(_built_mark().read_text().strip())
        first = min(last + timedelta(days=1), today - timedelta(days=1))
        return max(first, today - timedelta(days=MAX_DAYS))
    except (OSError, ValueError):
        return today - timedelta(days=DAYS)


def run() -> str:
    """Build the numbers, one run at a time (a send runs this too)."""
    out_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    with (out_dir() / ".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return "session numbers: none (another build is running)"
        return _run()


def _run() -> str:
    today = datetime.now(UTC).date()
    first = _first_day(today)
    since = datetime.combine(first, datetime.min.time(), UTC).timestamp()  # the day's start
    try:
        days, bad, big, skipped = collect(source(), since, log_carry._hold_words())
    except NoSessionsError as e:
        return f"session numbers: none ({e})"
    days = {day: lines for day, lines in days.items() if day >= first.isoformat()}
    written = write(days)
    # The mark says which days are whole: the log send carries only those. A file that could
    # not be read holds it back (read again next time); one too big to read never will be
    # read, so it is said every time but does not hold the numbers up.
    if not bad:
        log_carry._write(_built_mark(), (today - timedelta(days=1)).isoformat())
    n = sum(1 for lines in days.values() for x in lines if x["kind"] == "request")
    note = f"; {bad} session file(s) or folder(s) could not be read" if bad else ""
    note += f"; {big} session file(s) too big to read were left out" if big else ""
    note += f"; {skipped} usage line(s) without a readable request were left out" if skipped else ""
    return f"session numbers: {n} request(s) over {len(written)} day(s){note}"


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__.split("\n\n")[1])
        return 2
    try:
        print(run())
    except log_carry.CarryError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
