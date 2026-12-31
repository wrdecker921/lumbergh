"""Rebuild work-feed events for a past time range from what is already on disk.

`lb work backfill --since T [--until T] --out FILE.jsonl` writes the same events as the
live feed (format v1, see work_feed), each marked "src": "backfill", opening with a
snapshot at --since built from what was known then, so the file replays on its own.
--since and --until are ISO times; one with no offset is the machine's local time
(2026-12-31T06:00), Z or an offset says its zone; the run prints the window in both.
Read only: it reads files and git, and makes one GET to the running server for the
comms it still holds in memory. It changes nothing anywhere.

Sources, and what each gives:

- Claude Code transcripts (~/.claude/projects/<workdir>/<id>.jsonl) of each Lumbergh
  session: a submitted prompt is working, a turn's end (stop_reason end_turn) is idle,
  the reply's first line is the blurb, a reply ending in NEEDS FROM BILLY raises needs
  you until the next prompt. A Bash tool call running `lb-send <session> "..."` or
  `lb prompt --session <s> "..."` is a send from this session; it ends (QUA-348) when
  the receiver next goes idle: the receiver's own next turn end when it has a
  transcript, else the END line of a reviewer's reply found in a later tool result,
  else when lb-send returned (it waits for the receiver to rest). A prompt whose text
  starts "From <session>:" is a send from that session too.
- gemini-neon-reviewer and other sessions with no transcript: working from a send to it
  until that send ends; reviews: a send "[<ticket> rN] ..." to a reviewer is round N of
  that ticket's work item, its verdict SHIP or DO NOT SHIP from the reply.
- `lb-ship-review` tool calls: a review by lb-ship-review, its result "== SHIP" or
  "== HOLD".
- reviews/log.jsonl: Lumbergh's own review jobs (start, end, verdict, findings).
- each worktree's HEAD reflog: commit times (a blurb), and the branch tip over time.
- ship receipts (ship-reviews/<tree>, first line SHIP): ready, at the receipt's time.
- ship tags (ship/*) in the work's repo: shipped, at the tag's time, once the tag holds
  the branch's own work (the commit itself, or the same patches).
- GET /api/comms on the running server: sends it still remembers (about 30 minutes).

What can't be known is guessed and said so in the summary this returns: a send whose
end was never seen ends 15 minutes later ("expired"), and a review in the log, which does
not say its round, is numbered in the order the item's reviews started.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from lumbergh import work_state

SRC = "backfill"
LOOKBACK_SECS = 24 * 3600
SEND_CAP_SECS = 15 * 60
TEXT_MAX = 120

# --- small helpers --------------------------------------------------------------------


def parse_time(value: str | float | int) -> float:
    """Epoch seconds from an ISO time (Z or offset; naive means UTC) or a number."""
    if isinstance(value, int | float):
        return float(value)
    v = value.strip()
    if re.fullmatch(r"\d+(\.\d+)?", v):
        return float(v)
    dt = datetime.fromisoformat(v)  # Python 3.11+ reads a trailing Z
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def parse_cli_time(value: str) -> float:
    """A time a person typed (--since, --until): like parse_time, except that with no
    offset it is the machine's local time, since that is what someone typing
    2026-12-31T06:00 means. Z and explicit offsets mean what they say."""
    v = value.strip()
    if re.fullmatch(r"\d+(\.\d+)?", v):
        return float(v)
    dt = datetime.fromisoformat(v)
    if dt.tzinfo is None:
        dt = dt.astimezone()  # a naive datetime read as local time
    return dt.timestamp()


def describe_window(since: float, until: float) -> str:
    """The window in UTC and in the machine's zone, e.g.
    "2026-12-31 12:00Z to 18:14Z (06:00 to 12:14 CST)"."""

    def span(a: datetime, b: datetime, suffix: str) -> tuple[str, str]:
        if a.date() == b.date():
            return f"{a:%Y-%m-%d %H:%M}{suffix}", f"{b:%H:%M}{suffix}"
        return f"{a:%Y-%m-%d %H:%M}{suffix}", f"{b:%Y-%m-%d %H:%M}{suffix}"

    u0, u1 = (datetime.fromtimestamp(t, tz=UTC) for t in (since, until))
    l0, l1 = (datetime.fromtimestamp(t).astimezone() for t in (since, until))
    utc = " to ".join(span(u0, u1, "Z"))
    a, b = span(l0, l1, "")
    if l0.date() == l1.date():
        a = f"{l0:%H:%M}"
    return f"{utc} ({a} to {b} {l1.tzname()})"


def _short(text: str, n: int = TEXT_MAX) -> str:
    one = " ".join(text.split())
    return one if len(one) <= n else one[: n - 1].rstrip() + "…"


def _first_line(text: str) -> str:
    from lumbergh.last_reply import shorten

    return work_state.blurb_of({"name": "", "last_reply": shorten(text)}, 0.0)


def _resolved(p: str | None) -> str | None:
    if not p:
        return None
    try:
        return str(Path(p).resolve())
    except OSError:
        return p


# --- transcripts ----------------------------------------------------------------------


@dataclass
class Fact:
    t: float
    kind: str  # prompt | turn_end | tool | result
    text: str = ""
    tool_id: str = ""


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            b.get("text", "") if isinstance(b, dict) else str(b) for b in content
        )  # fmt: skip
    return ""


_NOT_PROMPTS = ("<local-command", "<command-name>", "<command-message>", "Caveat:")


def _blocks(content) -> list[dict]:
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _user_facts(t: float, content) -> list[Fact]:
    """A user entry: tool results, or a prompt (not a local command's output)."""
    results = [b for b in _blocks(content) if b.get("type") == "tool_result"]
    if results:
        return [
            Fact(t, "result", _content_text(b.get("content")), b.get("tool_use_id", ""))
            for b in results
        ]
    text = _content_text(content).strip()
    return [Fact(t, "prompt", text)] if text and not text.startswith(_NOT_PROMPTS) else []


def _assistant_facts(t: float, msg: dict) -> list[Fact]:
    """An assistant entry: its Bash tool calls, and the end of its turn with its text."""
    blocks = _blocks(msg.get("content"))
    out = [
        Fact(t, "tool", str((b.get("input") or {}).get("command", "")), b.get("id", ""))
        for b in blocks
        if b.get("type") == "tool_use" and b.get("name") == "Bash"
    ]
    if msg.get("stop_reason") == "end_turn":
        text = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        out.append(Fact(t, "turn_end", text))
    return out


def _entry_time(e: dict) -> float | None:
    try:
        return parse_time(e["timestamp"]) if e.get("timestamp") else None
    except (ValueError, TypeError):
        return None


def parse_transcript(lines) -> tuple[str | None, list[Fact]]:
    """(the transcript's cwd, its facts in order) from a Claude Code transcript."""
    cwd = None
    facts: list[Fact] = []
    for line in lines:
        try:
            e = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(e, dict):
            continue
        cwd = cwd or e.get("cwd")
        t = _entry_time(e)
        if t is None:
            continue
        msg = e.get("message") or {}
        if e.get("type") == "user" and not e.get("isMeta"):
            facts.extend(_user_facts(t, msg.get("content")))
        elif e.get("type") == "assistant":
            facts.extend(_assistant_facts(t, msg))
    return cwd, facts


def _dedupe(facts: list[Fact]) -> list[Fact]:
    """A transcript repeats an assistant entry as it streams: keep each tool call and
    result once (by id), and each prompt or turn end once (by time and text)."""
    seen: set[tuple] = set()
    out = []
    for f in facts:
        key = (f.kind, f.tool_id) if f.tool_id else (f.kind, f.t, f.text[:200])
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def project_dir_names(workdir: str) -> set[str]:
    """Claude Code's project folder names for a workdir (it replaces / and . with -),
    for both spellings of a home under /var/home."""
    out = set()
    for p in {workdir, _resolved(workdir) or workdir}:
        out.add(re.sub(r"[/.]", "-", p))
        if p.startswith("/var/home/"):
            out.add(re.sub(r"[/.]", "-", p[len("/var") :]))
        elif p.startswith("/home/"):
            out.add(re.sub(r"[/.]", "-", "/var" + p))
    return out


# --- commands in tool calls -----------------------------------------------------------

_LB_SEND = re.compile(
    r"""\blb-send\s+(?P<q>['"]?)(?P<to>[\w.@-]+)(?P=q)\s+(?P<text>.*)""", re.DOTALL
)
_LB_PROMPT = re.compile(r"""\blb\s+prompt\b(?P<rest>.*)""", re.DOTALL)
_SESSION_FLAG = re.compile(r"""--session\s+(?P<q>['"]?)(?P<to>[\w.@-]+)(?P=q)""")
_TICKET_ROUND = re.compile(r"\[(?P<ticket>[A-Za-z][\w-]*?)\s+r(?P<round>\d+)\]")
# lb-ship-review run as a command (not named in a message): at the very start of the
# command, or after ; && || | $( or `timeout N` on the same line, optionally with a path.
_SHIP_REVIEW = re.compile(
    r"(?:\A\s*|[;&|][ \t]*|\$\([ \t]*|\btimeout[ \t]+\d+[ \t]+)(?:[\w./~-]*/)?lb-ship-review[ \t]+(?P<args>[^;&|)\n]*)"
)


def ship_review_target(command: str) -> str | None:
    """The target of an lb-ship-review run in ``command`` (its first argument that is
    not a flag or a flag's value), or None when the command doesn't run it."""
    m = _SHIP_REVIEW.search(command)
    if not m:
        return None
    words = m.group("args").split()
    i = 0
    while i < len(words):
        w = words[i]
        if w.startswith("--"):
            i += 1 if "=" in w else 2
            continue
        return w.strip("\"'") if not w.startswith(("$", "2>", ">")) else None
    return None


_FROM = re.compile(r"^\s*\[?From:?\s+(?P<from>[\w.@-]+)\]?\s*[:\-—]", re.IGNORECASE)


def _unquote(text: str) -> str:
    text = text.strip()
    if text[:1] in "\"'":
        q = text[0]
        end = text.find(q, 1)
        return text[1:end] if end > 0 else text[1:]
    return text


_SEND_VERB = re.compile(r"\blb-send\b|\blb\s+prompt\b|/api/agent/sessions/\S*/prompt")


_PROMPT_API = re.compile(r"/api/agent/sessions/(?P<to>[^/\s\"']+)/prompt")


def _mentions(command: str, known: set[str]) -> list[str]:
    """Known session names a command mentions as words, not inside a path or a longer
    name (~/.config/lumbergh is no mention of the session lumbergh)."""
    return [
        n
        for n in sorted(known, key=len, reverse=True)
        if re.search(rf"(?<![\w./~-]){re.escape(n)}(?![\w/-])", command)
    ]


def receivers_in_command(command: str, known: set[str]) -> list[tuple[str, str | None]]:
    """(receiver, literal text or None) for each known session a command prompts: the
    one lb-send or lb prompt names, each /api/agent/sessions/<name>/prompt it calls, or,
    when the target is a variable (a loop over sessions), each known session the
    command names. Text that isn't literal ($(cat ...), a loop variable) is None, to be
    taken from the receiver's next prompt."""
    if not _SEND_VERB.search(command):
        return []
    hit = send_in_command(command)
    if hit and hit[0] in known:
        text = hit[1] if hit[1] and "$" not in hit[1] else None
        return [(hit[0], text)]
    targets = [m.group("to") for m in _PROMPT_API.finditer(command)]
    literal = [t for t in targets if t in known]
    if literal:
        return [(t, None) for t in dict.fromkeys(literal)]
    variable = any(t.startswith("$") for t in targets) or bool(
        re.search(r"\blb-send\s+[\"']?\$|--session\s+[\"']?\$", command)
    )
    return [(n, None) for n in _mentions(command, known)] if variable else []


def send_in_command(command: str) -> tuple[str, str] | None:
    """(receiver, text) when a shell command prompts another session."""
    m = _LB_SEND.search(command)
    if m:
        return m.group("to"), _unquote(m.group("text"))
    m = _LB_PROMPT.search(command)
    if m:
        to = _SESSION_FLAG.search(m.group("rest"))
        if to:
            rest = _SESSION_FLAG.sub("", m.group("rest"))
            rest = re.sub(r"--wait\b", "", rest)
            return to.group("to"), _unquote(rest)
    return None


def sender_in_prompt(text: str) -> str | None:
    m = _FROM.match(text)
    return m.group("from") if m else None


# --- git ------------------------------------------------------------------------------


def _git(cwd: str, *args: str) -> str:
    try:
        out = subprocess.run(
            ["git", "-C", cwd, *args], capture_output=True, text=True, errors="replace", timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout if out.returncode == 0 else ""


def reflog(workdir: str) -> list[tuple[float, str, str]]:
    """(time, sha, what) for each move of the worktree's HEAD, oldest first."""
    out = _git(workdir, "log", "-g", "--date=unix", "--format=%gd%x09%H%x09%gs", "HEAD")
    rows = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        m = re.search(r"\{(\d+)\}", parts[0])
        if m:
            rows.append((float(m.group(1)), parts[1], parts[2]))
    return sorted(rows)


_OWN_ENTRY = ("commit", "cherry-pick", "rebase (pick)", "rebase (reword)", "revert")


def ship_tags(repo: str) -> list[tuple[float, str, str]]:
    """(time, tag, commit) for each ship/* tag, oldest first."""
    out = _git(
        repo, "for-each-ref", "refs/tags/ship/",
        "--format=%(refname:short)%09%(taggerdate:unix)%09%(creatordate:unix)%09%(*objectname)%(objectname)",
    )  # fmt: skip
    rows = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 4:
            continue
        name, tagged, created, sha = parts
        when = tagged or created
        if when:
            rows.append((float(when), name, sha[:40]))
    return sorted(rows)


def contains_work(repo: str, tip: str, prod: str) -> bool:
    """Whether ``prod`` holds ``tip``'s change: the commit itself, or its patches
    (a rebased or squashed ship)."""
    from lumbergh import work_feed

    if subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", tip, prod],
                      capture_output=True).returncode == 0:  # fmt: skip
        return True
    return work_feed._shipped_as_patches(repo, tip, prod)


# --- the build ------------------------------------------------------------------------


@dataclass
class Session:
    name: str
    kind: str
    role: str
    repo: str | None
    parent: str | None
    branch: str | None
    workdir: str | None
    state: str = "idle"


@dataclass
class Item:
    stage: str = "building"
    by: str = "derived"
    note: str | None = None
    since: float = 0.0
    needs: str | None = None
    rounds: int = 0
    open_rounds: dict[str, int] = field(default_factory=dict)  # reviewer -> its last round
    blurb: str = ""


@dataclass
class Build:
    events: list[dict] = field(default_factory=list)
    guessed: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    n_send: int = 0

    def ev(self, t: float, event_type: str, **fields) -> None:
        self.events.append({"v": 1, "t": round(t, 3), "type": event_type, "src": SRC, **fields})


def load_sessions(config_dir: Path) -> dict[str, Session]:
    try:
        stored = json.loads((config_dir / "sessions.json").read_text()).get("sessions", {})
    except (OSError, ValueError):
        stored = {}
    metas = list(stored.values())
    by_workdir = {
        _resolved(m.get("workdir")): m.get("name")
        for m in metas
        if m.get("workdir") and m.get("type") != "worktree"
    }
    out: dict[str, Session] = {}
    for m in metas:
        name = m.get("name")
        if not name:
            continue
        workdir = m.get("workdir")
        parent_repo = m.get("worktree_parent_repo")
        facts = {
            "name": name,
            "kind": work_state.kind_of(name, workdir, m.get("kind")),
            "type": m.get("type", "direct"),
            "branch": m.get("worktree_branch"),
        }
        out[name] = Session(
            name=name,
            kind=facts["kind"],
            role=work_state.role_of(facts),
            repo=Path(parent_repo or workdir or name).name,
            parent=by_workdir.get(_resolved(parent_repo)) if parent_repo else None,
            branch=m.get("worktree_branch"),
            workdir=workdir,
        )
    return out


def _session_event(s: Session) -> dict:
    return {
        "name": s.name, "kind": s.kind, "role": s.role, "repo": s.repo, "parent": s.parent,
        "branch": s.branch, "ticket": work_state.ticket_of(s.branch, s.name), "state": s.state,
    }  # fmt: skip


def _item_for_ticket(sessions: dict[str, Session], ticket: str) -> str | None:
    """The work item a "[<ticket> rN]" review is for: the item whose name or branch is,
    or starts with, the ticket (qua-337 -> qua-337-upstream, feature/qua-337-upstream)."""
    want = ticket.lower()
    for s in sessions.values():
        if s.role != "item":
            continue
        for text in (s.name, (s.branch or "").rsplit("/", 1)[-1]):
            t = text.lower()
            if t and (t == want or t.startswith(want + "-")):
                return s.name
    return None


@dataclass
class Raw:
    """Every fact gathered, before it becomes events."""

    transcripts: dict[str, list[Fact]] = field(default_factory=dict)
    reflogs: dict[str, list[tuple[float, str, str]]] = field(default_factory=dict)
    created: dict[str, float] = field(default_factory=dict)
    tags: list[tuple[float, str, str]] = field(default_factory=list)
    receipts: dict[str, tuple[str, float]] = field(default_factory=dict)
    review_log: list[dict] = field(default_factory=list)
    comms: list[dict] = field(default_factory=list)
    comms_error: str | None = None  # why the server's sends could not be read
    repo_dirs: dict[str, str] = field(default_factory=dict)


def _read_transcript(f: Path, start: float, until: float) -> list[Fact]:
    try:
        if f.stat().st_mtime < start:
            return []
        with f.open() as fh:
            _cwd, facts = parse_transcript(fh)
    except OSError:
        return []
    return [x for x in facts if start <= x.t <= until]


def _gather_transcripts(
    sessions: dict[str, Session], claude_dir: Path, start: float, until: float
) -> dict[str, list[Fact]]:
    """Each session's transcript facts in the range, by the workdir they ran in."""
    dirs: dict[str, str] = {}
    for s in sessions.values():
        for d in project_dir_names(s.workdir) if s.workdir else ():
            dirs.setdefault(d, s.name)
    out: dict[str, list[Fact]] = {}
    read: set[str] = set()  # /home and /var/home can be one folder: read each file once
    for d, name in dirs.items():
        folder = claude_dir / d
        files = sorted(folder.glob("*.jsonl")) if folder.is_dir() else []
        for f in files:
            real = os.path.realpath(f)
            if real not in read:
                read.add(real)
                out.setdefault(name, []).extend(_read_transcript(f, start, until))
    return {n: _dedupe(sorted(fs, key=lambda x: x.t)) for n, fs in out.items() if fs}


def _gather_worktrees(sessions: dict[str, Session], config_dir: Path, raw: Raw) -> None:
    """When each worktree session's worktree was made, and its repo."""
    try:
        wts = json.loads((config_dir / "worktrees.json").read_text())
    except (OSError, ValueError):
        return
    by_dir = {_resolved(s.workdir): s.name for s in sessions.values() if s.workdir}
    for table in wts.values() if isinstance(wts, dict) else []:
        for row in (table or {}).values():
            name = by_dir.get(_resolved(row.get("path")))
            if not name:
                continue
            if row.get("created_at"):
                raw.created[name] = parse_time(row["created_at"])
            if row.get("parent_repo"):
                raw.repo_dirs[name] = row["parent_repo"]


def _gather_receipts() -> dict[str, tuple[str, float]]:
    """Ship receipts: tree -> (first line, when written)."""
    folder = Path(
        os.environ.get("LUMBERGH_SHIP_REVIEWS", Path.home() / ".config/lumbergh/ship-reviews")
    )
    out = {}
    for f in folder.iterdir() if folder.is_dir() else []:
        try:
            out[f.name] = (f.read_text().split("\n", 1)[0].strip(), f.stat().st_mtime)
        except OSError:
            continue
    return out


def _gather_review_log(config_dir: Path, start: float, until: float) -> list[dict]:
    try:
        lines = (config_dir / "reviews" / "log.jsonl").read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and _in_window(e.get("at"), start, until):
            out.append(e)
    return out


def gather(
    config_dir: Path, claude_dir: Path, since: float, until: float, server: str | None
) -> tuple[dict[str, Session], Raw]:
    """Every fact the sources hold for [since - LOOKBACK_SECS, until]. Read only."""
    sessions = load_sessions(config_dir)
    start = since - LOOKBACK_SECS
    raw = Raw(transcripts=_gather_transcripts(sessions, claude_dir, start, until))
    _gather_worktrees(sessions, config_dir, raw)
    for s in sessions.values():
        if s.role == "item" and s.workdir and Path(s.workdir).is_dir():
            raw.reflogs[s.name] = [r for r in reflog(s.workdir) if start <= r[0] <= until]
    for repo in set(raw.repo_dirs.values()):
        raw.tags.extend(t for t in ship_tags(repo) if start <= t[0] <= until)
    raw.tags.sort()
    raw.receipts = _gather_receipts()
    raw.review_log = _gather_review_log(config_dir, start, until)
    if server:
        try:
            raw.comms = [c for c in fetch_comms(server) if _in_window(c.get("at"), start, until)]
        except CommsUnreadError as e:
            raw.comms_error = str(e)
    return sessions, raw


def _in_window(at, start: float, until: float) -> bool:
    try:
        return start <= parse_time(at) <= until
    except (ValueError, TypeError, AttributeError):
        return False


class CommsUnreadError(Exception):
    """The running server's sends could not be read; the message says why."""


def fetch_comms(server: str) -> list[dict]:
    """GET <server>/api/comms: the sends the running server still holds. Read only. Raises
    CommsUnreadError when it can't be read, so that is not taken for "there were none"."""
    import httpx

    from lumbergh import agent_token

    try:
        r = httpx.get(
            f"{server}/api/comms",
            headers={"X-Lumbergh-Agent-Token": agent_token.read_token() or ""},
            timeout=10,
        )
        if r.status_code != 200:
            raise CommsUnreadError(f"the server answered {r.status_code}")
        return list(r.json().get("comms", []))
    except httpx.HTTPError as e:
        raise CommsUnreadError(f"no answer from the server ({type(e).__name__})") from e
    except (ValueError, AttributeError) as e:
        raise CommsUnreadError("the server's answer made no sense") from e


# --- facts to events ------------------------------------------------------------------


@dataclass
class Send:
    t: float
    frm: str | None
    to: str
    text: str
    end: float | None = None
    why: str = "receiver_idle"
    ticket: str | None = None
    round: int | None = None
    verdict: str | None = None
    findings: int | None = None
    sid: str = ""
    full: str = ""


_END_LINE = r"^\s*END\s+{ticket}\s+r{round}\s*$"


_VERDICT_LINE = re.compile(r"^\W*(DO\s+NOT\s+SHIP|SHIP)\W*$", re.MULTILINE | re.IGNORECASE)


def _verdict(reply: str, prompt: str = "") -> tuple[str | None, int]:
    """A reviewer's verdict (its last line that is just SHIP or DO NOT SHIP) and how many
    MUST FIX findings it lists, not counting the words in the prompt it echoes."""
    findings = max(
        0, len(re.findall(r"MUST\s+FIX", reply)) - len(re.findall(r"MUST\s+FIX", prompt))
    )
    lines = _VERDICT_LINE.findall(reply)
    if not lines:
        return None, findings
    return ("fix" if "NOT" in lines[-1].upper() else "ship"), findings


def _review_end(s: Send, after: float, results: list[Fact]) -> None:
    """For a "[<ticket> rN]" send: the reviewer's END line in a later tool result ends
    it, with the verdict and findings of the reply before it."""
    if not (s.ticket and s.round):
        return
    line = re.compile(
        _END_LINE.format(ticket=re.escape(s.ticket), round=s.round), re.MULTILINE | re.IGNORECASE
    )
    for r in results:
        m = line.search(r.text) if r.t >= after else None
        if m:
            s.end, s.why = r.t, "end_line"
            s.verdict, s.findings = _verdict(r.text[: m.start()], s.full)
            return


def _sends_from_tool(
    name: str, f: Fact, results: list[Fact], raw: Raw, known: set[str]
) -> list[Send]:
    """The sends one tool call made (lb-send, lb prompt, or a curl to the prompt API)."""
    out = []
    for to, literal in receivers_in_command(f.text, known - {name}):
        text = literal
        if text is None:  # take what the receiver was sent: its next prompt
            nxt = next(
                (
                    x
                    for x in raw.transcripts.get(to, [])
                    if x.kind == "prompt" and f.t <= x.t <= f.t + 120
                ),
                None,
            )
            text = nxt.text if nxt else ""
        s = Send(f.t, name, to, _short(text), full=text)
        m = _TICKET_ROUND.search(text)
        if m:
            s.ticket, s.round = m.group("ticket"), int(m.group("round"))
            _review_end(s, f.t, results)
        if s.end is None:
            own = next((r for r in results if r.tool_id == f.tool_id and r.t >= f.t), None)
            if own and not re.search(r"Exit code 124|timed out", own.text):
                s.end = own.t  # lb-send returned: the receiver rested
        out.append(s)
    return out


def _transcript_sends(name: str, facts: list[Fact], raw: Raw, known: set[str]) -> list[Send]:
    """The sends one session's transcript shows: prompts naming their sender, and the
    tool calls it prompted other sessions with."""
    results = [f for f in facts if f.kind == "result"]
    out: list[Send] = []
    for f in facts:
        frm = sender_in_prompt(f.text) if f.kind == "prompt" else None
        if frm and frm != name:
            out.append(Send(f.t, frm, name, _short(_FROM.sub("", f.text))))
        elif f.kind == "tool":
            out.extend(_sends_from_tool(name, f, results, raw, known))
    return out


def _comms_sends(raw: Raw, seen: list[Send]) -> list[Send]:
    """The server's comms (only the last half hour or so), where no transcript showed them."""
    out = []
    for c in raw.comms:
        try:
            at = parse_time(c["at"])
        except (KeyError, ValueError, TypeError):
            continue
        to = c.get("to")
        dup = any(x.to == to and x.frm == c.get("from") and abs(x.t - at) < 10 for x in seen)
        if not to or dup:
            continue
        s = Send(at, c.get("from"), str(to), "")
        if c.get("ended_at"):
            s.end, s.why = float(c["ended_at"]), c.get("why") or "receiver_idle"
        out.append(s)
    return out


def _end_by_receiver(s: Send, raw: Raw, b: Build) -> None:
    """QUA-348: a send with no end seen ends when its receiver next goes idle (or, with
    no sign of that, 15 minutes later, said to be a guess)."""
    ends = [f.t for f in raw.transcripts.get(s.to, []) if f.kind == "turn_end" and f.t > s.t]
    if ends:
        s.end = ends[0]
        return
    s.end, s.why = s.t + SEND_CAP_SECS, "expired"
    b.guessed.append(f"send {s.frm} -> {s.to} at {_iso(s.t)}: end unknown, ended 15 min later")


def find_sends(sessions: dict[str, Session], raw: Raw, b: Build) -> list[Send]:
    """Every send the transcripts and the server's comms show, with when each ended."""
    known = set(sessions)
    sends: list[Send] = []
    for name, facts in raw.transcripts.items():
        sends.extend(_transcript_sends(name, facts, raw, known))
    sends.extend(_comms_sends(raw, sends))
    sends.sort(key=lambda x: x.t)
    for s in sends:
        if s.end is None:
            _end_by_receiver(s, raw, b)
    for i, s in enumerate(sends):
        s.sid = f"b{i + 1}"
    return sends


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, tz=UTC).strftime("%Y-%m-%dT%H:%MZ")


class Timeline:
    """Folds facts into events, keeping each session's state and each item's stage."""

    def __init__(self, sessions: dict[str, Session], b: Build):
        self.sessions = sessions
        self.items = {n: Item() for n, s in sessions.items() if s.role == "item"}
        self.b = b
        self.alive: set[str] = set()
        # A bundle review's target -> the items it was taken to cover.
        self.bundles: dict[str, list[str]] = {}

    def appear(self, t: float, name: str) -> None:
        if name in self.alive or name not in self.sessions:
            return
        self.alive.add(name)
        self.b.ev(t, "session", **_session_event(self.sessions[name]))

    def state(self, t: float, name: str, state: str) -> None:
        s = self.sessions.get(name)
        if not s:
            return
        if name not in self.alive:  # first seen: it appears in this state
            s.state = state
            self.appear(t, name)
            return
        if s.state != state:
            s.state = state
            self.b.ev(t, "session", **_session_event(s))

    def stage(self, t: float, name: str, stage: str, note: str | None = None) -> None:
        it = self.items.get(name)
        if not it or it.stage == stage:
            return
        self.appear(t, name)
        it.stage, it.since, it.note = stage, t, note
        self.b.ev(t, "stage", item=name, stage=stage, by="derived", note=note, since=round(t, 3))

    def blurb(self, t: float, name: str, text: str) -> None:
        if not text or name not in self.sessions:
            return
        self.appear(t, name)
        if name in self.items:
            self.items[name].blurb = text
        self.b.ev(t, "blurb", name=name, text=text)

    def needs(self, t: float, name: str, why: str | None) -> None:
        it = self.items.get(name)
        if not it or it.needs == why:
            return
        it.needs = why
        self.b.ev(t, "flag", item=name, flag="needs_you", on=why is not None, why=why)

    def review(
        self, t: float, name: str, reviewer: str, phase: str, verdict=None, findings=None
    ) -> None:
        it = self.items.get(name)
        if not it:
            return
        if phase == "start":
            it.rounds += 1
            it.open_rounds[reviewer] = it.rounds
        # An end belongs to its own reviewer's start, whatever started in between.
        round_no = it.open_rounds.get(reviewer, max(1, it.rounds))
        self.b.ev(t, "review", item=name, reviewer=reviewer, round=round_no, phase=phase,
                  verdict=verdict, findings=findings)  # fmt: skip


def _ship_review_items(
    target: str, sessions: dict[str, Session], tl: Timeline, t: float, b: Build
) -> list[str]:
    """The work items a `lb-ship-review <target>` reviews: the one whose branch or name the
    target is; for a bundle of several, the items its last review covered, else the
    items ready at that moment (a guess)."""
    base = target.rsplit("/", 1)[-1]
    for name, s in sessions.items():
        names = (name, s.branch, (s.branch or "").rsplit("/", 1)[-1])
        if name in tl.items and (target in names or base in names):
            return [name]
    if target in tl.bundles:
        return tl.bundles[target]
    ready = sorted(n for n, it in tl.items.items() if it.stage == "ready")
    if ready:
        tl.bundles[target] = ready
        b.guessed.append(f"lb-ship-review {target} at {_iso(t)}: taken to cover {', '.join(ready)}")
    return ready


_VERDICT_RESULT = re.compile(r"== (SHIP|HOLD) \(")


def _logged_findings(e: dict) -> int:
    """How many findings a logged review had, as the live feed counts them: the log keeps
    their ids, and a count for each severity."""
    if isinstance(e.get("finding_ids"), list):
        return len(e["finding_ids"])
    counts = e.get("findings")
    return sum(counts.values()) if isinstance(counts, dict) else 0


class Builder:
    """Turns the gathered facts into events: each fact becomes a timed action, and the
    actions, in time order, run through one handler each (on_<action>)."""

    def __init__(self, sessions: dict[str, Session], raw: Raw):
        self.sessions = sessions
        self.raw = raw
        self.b = Build()
        self.tl = Timeline(sessions, self.b)
        self.sends = find_sends(sessions, raw, self.b)
        self.b.n_send = len(self.sends)
        self.acts: list[tuple[float, int, str, tuple]] = []  # (t, order, action, args)
        # Per reviewer, the sends to it still open: the first is in review, the rest wait.
        self.reviewing: dict[str, list[tuple[str, Send]]] = {}
        self.own_tip: dict[str, str] = {}

    def at(self, t: float, order: int, action: str, *args) -> None:
        self.acts.append((t, order, action, args))

    # facts -> actions

    def collect(self) -> None:
        for name, t in self.raw.created.items():
            self.at(t, 0, "created", name)
        for name, facts in self.raw.transcripts.items():
            self.collect_transcript(name, facts)
        for s in self.sends:
            self.at(s.t, 2, "send", s)
            self.at(s.end or s.t, 4, "send_end", s)
        for name, rows in self.raw.reflogs.items():
            self.collect_reflog(name, rows)
        for e in self.raw.review_log:
            self.collect_review_log(e)
        for t, tag, sha in self.raw.tags:
            self.at(t, 6, "tag", tag, sha)
        self.acts.sort(key=lambda a: (a[0], a[1]))

    def collect_review_log(self, e: dict) -> None:
        """A review job Lumbergh ran itself, logged once, when it finished."""
        if not e.get("session") or e.get("event") or e.get("state") != "ready":
            return
        end = parse_time(e["at"])
        self.at(end - float(e.get("duration_s") or 0), 3, "review_log_start", e)
        self.at(end, 3, "review_log_end", e)

    def collect_transcript(self, name: str, facts: list[Fact]) -> None:
        for f in facts:
            if f.kind == "prompt":
                self.at(f.t, 1, "prompt", name, f.text)
            elif f.kind == "turn_end":
                self.at(f.t, 5, "turn_end", name, f.text)
            elif f.kind == "tool" and send_in_command(f.text) is None:
                target = ship_review_target(f.text)
                if target:
                    self.collect_ship_review(f, target, facts)

    def collect_ship_review(self, f: Fact, target: str, facts: list[Fact]) -> None:
        """An lb-ship-review run: its start, and its end at the first later result that
        shows its verdict (a background run's output is read in a later call)."""
        job: dict = {"target": target, "items": []}
        self.at(f.t, 2, "ship_review_start", job)
        done = next(
            (
                r
                for r in facts
                if r.kind == "result" and r.t >= f.t and _VERDICT_RESULT.search(r.text)
            ),
            None,
        )
        if done:
            verdict = "ship" if "== SHIP (" in done.text else "fix"
            findings = len(re.findall(r"MUST FIX", done.text))
            self.at(done.t, 3, "ship_review_end", job, verdict, findings)

    def collect_reflog(self, name: str, rows: list[tuple[float, str, str]]) -> None:
        for t, sha, what in rows:
            if not what.startswith(_OWN_ENTRY):
                continue
            self.at(t, 3, "commit", name, sha, what.split(":", 1)[-1].strip())
            # A SHIP receipt for this commit's tree: ready, when the receipt was written.
            tree = _git(self.sessions[name].workdir or ".", "rev-parse", f"{sha}^{{tree}}").strip()
            receipt = self.raw.receipts.get(tree)
            if receipt and receipt[0] == "SHIP" and receipt[1] >= t:
                self.at(receipt[1], 6, "ready", name, sha)

    # actions -> events

    def run(self) -> Build:
        self.collect()
        for t, _order, action, args in self.acts:
            getattr(self, f"on_{action}")(t, *args)
        self.b.events.sort(key=lambda e: e["t"])
        return self.b

    def on_created(self, t: float, name: str) -> None:
        self.tl.appear(t, name)
        self.tl.stage(t, name, "next")

    def _back_to_building(self, t: float, name: str) -> None:
        it = self.tl.items.get(name)
        if it and it.stage in ("next", "ready", "shipped"):
            self.tl.stage(t, name, "building")

    def on_prompt(self, t: float, name: str, _text: str) -> None:
        self.tl.state(t, name, "working")
        self.tl.needs(t, name, None)
        self._back_to_building(t, name)

    def on_turn_end(self, t: float, name: str, text: str) -> None:
        from lumbergh.last_reply import asks_billy

        self.tl.state(t, name, "idle")
        self.tl.blurb(t, name, _first_line(text))
        if asks_billy(text):
            self.tl.needs(t, name, "NEEDS FROM BILLY in its last reply")

    def on_send(self, t: float, s: Send) -> None:
        tl = self.tl
        if s.frm:
            tl.appear(t, s.frm)
        if s.to not in self.raw.transcripts:
            tl.state(t, s.to, "working")  # no transcript: working while it has the send
        else:
            tl.appear(t, s.to)
        label = "review_request" if s.ticket else "other"
        self.b.ev(
            t,
            "send",
            id=s.sid,
            **{"from": s.frm},
            to=s.to,
            at=round(t, 3),
            label=label,
            text=s.text,
        )
        item = _item_for_ticket(self.sessions, s.ticket) if s.ticket else None
        if not item:
            return
        queue = self.reviewing.setdefault(s.to, [])
        queue.append((item, s))
        if len(queue) == 1:
            tl.stage(t, item, "review")
            tl.review(t, item, s.to, "start")
        else:
            tl.stage(t, item, "queued", note=f"waiting for {s.to}")

    def on_send_end(self, t: float, s: Send) -> None:
        self.b.ev(t, "send_end", id=s.sid, why=s.why)
        queue = self.reviewing.get(s.to, [])
        mine = next((q for q in queue if q[1] is s), None)
        if mine:
            queue.remove(mine)
            self.tl.review(t, mine[0], s.to, "end", s.verdict or "fix", s.findings)
            self.tl.stage(t, mine[0], "ready" if s.verdict == "ship" else "fixing")
            if queue:  # the next in line gets the reviewer
                self.tl.stage(t, queue[0][0], "review")
                self.tl.review(t, queue[0][0], s.to, "start")
        still_open = any(x.to == s.to and x.t <= t < (x.end or 0) for x in self.sends if x is not s)
        if s.to not in self.raw.transcripts and not still_open:
            self.tl.state(t, s.to, "idle")

    def on_ship_review_start(self, t: float, job: dict) -> None:
        job["items"] = _ship_review_items(job["target"], self.sessions, self.tl, t, self.b)
        for name in job["items"]:
            self.tl.stage(t, name, "review")
            self.tl.review(t, name, "lb-ship-review", "start")

    def on_ship_review_end(self, t: float, job: dict, verdict: str, findings: int) -> None:
        for name in job["items"]:
            self.tl.review(t, name, "lb-ship-review", "end", verdict, findings)
            self.tl.stage(t, name, "ready" if verdict == "ship" else "fixing")

    def on_commit(self, t: float, name: str, sha: str, subject: str) -> None:
        self.own_tip[name] = sha
        self.tl.blurb(t, name, _short(f"committed: {subject}", 80))
        self._back_to_building(t, name)

    def on_ready(self, t: float, name: str, sha: str) -> None:
        if self.own_tip.get(name) == sha:
            self.tl.stage(t, name, "ready", note="SHIP receipt")

    def on_review_log_start(self, t: float, e: dict) -> None:
        name = e["session"]
        if name not in self.tl.items:
            return
        self.tl.review(t, name, str(e.get("reviewer") or "reviewer"), "start")
        round_no = self.tl.items[name].rounds
        if round_no > 1:  # the log does not say which round it was
            self.b.guessed.append(
                f"review of {name} at {_iso(t)}: round {round_no}, counted from its reviews so far"
            )

    def on_review_log_end(self, t: float, e: dict) -> None:
        verdict = "ship" if e.get("verdict") == "ship" else "fix"
        self.tl.review(
            t,
            e["session"],
            str(e.get("reviewer") or "reviewer"),
            "end",
            verdict,
            _logged_findings(e),
        )

    def on_tag(self, t: float, tag: str, sha: str) -> None:
        for name, tip in self.own_tip.items():
            repo = self.raw.repo_dirs.get(name)
            it = self.tl.items.get(name)
            if repo and it and it.stage != "shipped" and contains_work(repo, tip, sha):
                self.tl.stage(t, name, "shipped", note=tag)


def build(sessions: dict[str, Session], raw: Raw) -> Build:
    """Every event the facts give, in time order (before the snapshot is cut)."""
    return Builder(sessions, raw).run()


# --- the snapshot ---------------------------------------------------------------------


_SESSION_FIELDS = ("name", "kind", "role", "repo", "parent", "branch", "ticket", "state")


class _Picture:
    """The picture events build, for the opening snapshot: sessions, items, open sends."""

    def __init__(self) -> None:
        self.sessions: dict[str, dict] = {}
        self.items: dict[str, dict] = {}
        self.sends: dict[str, dict] = {}

    def apply(self, e: dict) -> None:
        handler = getattr(self, f"on_{e['type']}", None)
        if handler:
            handler(e)

    def on_session(self, e: dict) -> None:
        old = self.sessions.get(e["name"], {})
        self.sessions[e["name"]] = {**old, **{x: e.get(x) for x in _SESSION_FIELDS}}
        if e.get("role") == "item":
            self.items.setdefault(e["name"], _blank_item(e))

    def on_stage(self, e: dict) -> None:
        if e["item"] in self.items:
            self.items[e["item"]].update(
                stage=e["stage"], by=e["by"], note=e.get("note"), since=e.get("since")
            )

    def on_flag(self, e: dict) -> None:
        if e["item"] in self.items:
            self.items[e["item"]][e["flag"]] = {"on": e["on"], "why": e.get("why")}

    def on_blurb(self, e: dict) -> None:
        for table in (self.sessions, self.items):
            if e["name"] in table:
                table[e["name"]]["blurb"] = e["text"]

    def on_review(self, e: dict) -> None:
        it = self.items.get(e["item"])
        if it:
            it["rounds"] = max(it["rounds"], int(e.get("round") or 0))

    def on_send(self, e: dict) -> None:
        self.sends[e["id"]] = {x: e.get(x) for x in ("id", "from", "to", "at", "label", "text")}

    def on_send_end(self, e: dict) -> None:
        self.sends.pop(e["id"], None)


def fold(events: list[dict]) -> dict:
    """The picture the events before the snapshot time leave: sessions, items, open sends."""
    p = _Picture()
    for e in events:
        p.apply(e)
    for name, it in p.items.items():
        it["state"] = p.sessions.get(name, {}).get("state", "idle")
    return {
        "sessions": list(p.sessions.values()),
        "items": list(p.items.values()),
        "sends": list(p.sends.values()),
    }


def _blank_item(e: dict) -> dict:
    return {
        "item": e["name"], "name": e["name"], "kind": e.get("kind") or "code", "repo": e.get("repo"),
        "branch": e.get("branch"), "ticket": e.get("ticket"), "state": e.get("state") or "idle",
        "stage": "building", "by": "derived", "note": None, "since": None,
        "needs_you": {"on": False, "why": None}, "problem": {"on": False, "why": None},
        "blurb": "", "rounds": 0,
    }  # fmt: skip


def backfill(
    since: float,
    until: float,
    *,
    config_dir: Path,
    claude_dir: Path,
    server: str | None = None,
) -> tuple[list[dict], dict]:
    """The events for [since, until], snapshot first, and a summary (counts, guesses)."""
    sessions, raw = gather(config_dir, claude_dir, since, until, server)
    b = build(sessions, raw)
    before = [e for e in b.events if e["t"] < since]
    after = [e for e in b.events if since <= e["t"] <= until]
    # Sessions that existed at `since` but did nothing before it still belong in it.
    existed = {e["name"] for e in before if e["type"] == "session"}
    for name, s in sessions.items():
        born = raw.created.get(name)
        if name not in existed and (born is None or born < since):
            before.insert(
                0,
                {
                    "v": 1,
                    "t": since - 1,
                    "type": "session",
                    "src": SRC,
                    **_session_event(Session(**{**s.__dict__, "state": "idle"})),
                },
            )
    snap = fold(before)
    out = [{"v": 1, "t": round(since, 3), "type": "snapshot", "src": SRC, **snap}, *after]
    counts: dict[str, int] = {}
    for e in out:
        counts[e["type"]] = counts.get(e["type"], 0) + 1
    no_transcript = sorted(
        n
        for n in {e.get("to") for e in after if e["type"] == "send"}
        if n and n not in raw.transcripts
    )
    summary = {
        "events": len(out),
        "counts": counts,
        "transcripts": sorted(raw.transcripts),
        "no_transcript_receivers": no_transcript,
        "comms_from_server": len(raw.comms),
        "comms_error": raw.comms_error,
        "tags": [t[1] for t in raw.tags if since <= t[0] <= until],
        "guessed": b.guessed,
    }
    return out, summary


def write(path: Path, events: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("".join(json.dumps(e, separators=(",", ":")) + "\n" for e in events))
    tmp.replace(path)
