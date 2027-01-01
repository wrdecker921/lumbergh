"""Make a work-feed recording safe to show: invented names, no free text.

`lb work scrub <in.jsonl> <out.jsonl> [--map names.json]` rewrites a recording (from
`lb work record` or `lb work backfill`) so it can be shown without real work on screen:

- every name (session, repo, parent, branch, ticket, sender and receiver, reviewer,
  ship tag) is replaced by an invented one, the same everywhere in the file: repos
  become tidepool, driftwood, ...; work items tp-41-saved-search, tp-42-csv-export, ...
  with tickets TP-41, ...; the coordinator "coordinator"; researchers scout-...;
  journals daily-log; reviewers second-opinion, ...; anything else desk-.... A
  `--map` file ({"real name": "shown name"}) sets any of them itself.
- send texts become generic labels by kind ("Brief", "Review request, round 2",
  "Report", "2 findings", "Prompt"); blurbs become a generic line or nothing; stage
  notes and flag reasons become generic labels; every other free text is dropped.

Times, stages, states, rounds, verdicts and counts are kept, so it replays the same.
"""

from __future__ import annotations

import json
import re
from pathlib import Path  # noqa: TC003 - used at run time

from lumbergh.review_events import SENDER

REPOS = ["tidepool", "driftwood", "saltmarsh", "kelpbed", "rockpool", "seagrass"]
PREFIX = {
    "tidepool": "tp",
    "driftwood": "dw",
    "saltmarsh": "sm",
    "kelpbed": "kb",
    "rockpool": "rp",
    "seagrass": "sg",
}
ITEM_WORDS = [
    "saved-search", "csv-export", "onboarding", "tooltips", "dark-mode", "share-links",
    "bulk-edit", "offline-sync", "audit-log", "quick-filters", "keyboard-nav", "sso-login",
]  # fmt: skip
SCOUT_WORDS = ["pricing", "onboarding", "accessibility", "search", "exports", "mobile"]
REVIEWERS = ["second-opinion", "third-eye", "fresh-look", "final-review"]
DESK_WORDS = ["harbor", "lantern", "compass", "anchor", "beacon", "keel", "rudder", "mast"]

_TICKET_ROUND = re.compile(r"\[[^\]\s]+\s+r(\d+)\]")


def _pick(words: list[str], i: int) -> str:
    return words[i] if i < len(words) else f"{words[i % len(words)]}-{i // len(words) + 1}"


class Namer:
    """One invented name per real one, decided on first sight, by role."""

    def __init__(self, given: dict[str, str] | None = None):
        self.map: dict[str, str] = dict(given or {})
        self.repos: dict[str, str] = {}  # real repo -> invented repo
        self.counts: dict[str, int] = {}

    def _next(self, role: str) -> int:
        n = self.counts.get(role, 0)
        self.counts[role] = n + 1
        return n

    def repo(self, real: str | None) -> str | None:
        if not real:
            return real
        if real not in self.map:
            self.map[real] = _pick(REPOS, self._next("repo"))
        self.repos.setdefault(real, self.map[real])
        return self.map[real]

    def item(self, real: str, repo: str | None) -> str:
        if real in self.map:
            return self.map[real]
        n = self._next("item")
        shown_repo = self.repo(repo) or "tidepool"
        prefix = PREFIX.get(shown_repo.split("-")[0], shown_repo[:2])
        self.map[real] = f"{prefix}-{41 + n}-{_pick(ITEM_WORDS, n)}"
        return self.map[real]

    def session(
        self, real: str | None, kind: str | None = None, role: str | None = None
    ) -> str | None:
        if not real:
            return real
        if real in self.map:
            return self.map[real]
        if kind == "coordinator":
            n = self._next("coordinator")
            self.map[real] = "coordinator" if n == 0 else f"coordinator-{n + 1}"
        elif kind == "research":
            self.map[real] = f"scout-{_pick(SCOUT_WORDS, self._next('research'))}"
        elif kind == "journal":
            n = self._next("journal")
            self.map[real] = "daily-log" if n == 0 else f"daily-log-{n + 1}"
        elif role == "reviewer":
            self.map[real] = _pick(REVIEWERS, self._next("reviewer"))
        else:
            self.map[real] = f"desk-{_pick(DESK_WORDS, self._next('desk'))}"
        return self.map[real]

    def tag(self, real: str) -> str:
        if real not in self.map:
            self.map[real] = f"ship-{self._next('tag') + 1}"
        return self.map[real]

    def ticket(self, item_real: str) -> str | None:
        shown = self.map.get(item_real)
        m = re.match(r"([a-z]+)-(\d+)-", shown or "")
        return f"{m.group(1).upper()}-{m.group(2)}" if m else None


# --- the first pass: who is what -----------------------------------------------------


def _sessions_in(e: dict) -> list[dict]:
    if e["type"] == "snapshot":
        return list(e.get("sessions", []))
    return [e] if e["type"] == "session" else []


def _census(events: list[dict]) -> tuple[dict[str, dict], set[str]]:
    """Every session the file shows (first sight wins), and every name that reviews:
    the reviewer of a review, the receiver of a review request."""
    sessions: dict[str, dict] = {}
    reviewers: set[str] = set()
    for e in events:
        for s in _sessions_in(e):
            if s.get("name") and s.get("state") != "gone":
                sessions.setdefault(s["name"], s)
        if e["type"] == "review" and e.get("reviewer"):
            reviewers.add(e["reviewer"])
        if e["type"] == "send" and e.get("label") == "review_request" and e.get("to"):
            reviewers.add(e["to"])
    return sessions, reviewers


def _learn(events: list[dict], namer: Namer) -> None:
    """Decide every name before rewriting, so roles come from the whole file: a session
    that receives reviews is a reviewer, a parent of work items is their repo."""
    sessions, reviewers = _census(events)
    items = {n: x for n, x in sessions.items() if x.get("role") == "item"}
    parents: set[str] = {str(x["parent"]) for x in items.values() if x.get("parent")}
    # Repos that hold work come first (tidepool is the main one).
    for x in items.values():
        namer.repo(x.get("repo"))
    for p in parents:
        own = sessions.get(p, {}).get("repo") or p
        namer.map.setdefault(p, namer.repo(own) or p)
    for name, x in items.items():
        namer.item(name, x.get("repo"))
    for name, x in sessions.items():
        if name not in items and name not in parents:
            namer.session(name, x.get("kind"), "reviewer" if name in reviewers else x.get("role"))
    for r in sorted(reviewers - set(sessions)):
        namer.session(r, None, "reviewer")


# --- the second pass: rewrite --------------------------------------------------------


def _send_text(label: str | None, text: str | None) -> str:
    m = _TICKET_ROUND.search(text or "")
    if label == "review_request" or m:
        return f"Review request, round {m.group(1)}" if m else "Review request"
    return {"brief": "Brief", "report": "Report", "findings": "Findings"}.get(label or "", "Prompt")


def _blurb(text: str | None) -> str:
    t = (text or "").strip()
    if t.lower().startswith("committed"):
        return "Committed a change"
    if re.fullmatch(
        r"(ready to ship|passed in one round|idle|watching|quiet)\.?", t, re.IGNORECASE
    ):
        return t
    m = re.match(r"(\d+)\s+findings?\b", t, re.IGNORECASE)
    return f"{m.group(1)} findings" if m else ""


def _note(note: str | None, namer: Namer) -> str | None:
    if not note:
        return None
    if note == "SHIP receipt":
        return note
    m = re.match(r"waiting for (\S+)$", note)
    if m:
        return f"waiting for {namer.map.get(m.group(1), 'the reviewer')}"
    if note.startswith("ship/"):
        return namer.tag(note)
    return None


def _flag_why(flag: str, on: bool) -> str | None:
    if not on:
        return None
    return "Needs your answer" if flag == "needs_you" else "Problem"


# On a flag: real file paths, links and findings.
_FLAG_REAL = frozenset({"attach", "findings", "review", "diff"})


# The kinds of event rewritten whole by one method of Scrubber.
_WHOLE = {"snapshot": "snapshot", "send": "send", "review_run": "run", "review_answer": "run"}


class Scrubber:
    def __init__(self, namer: Namer):
        self.n = namer

    def name(self, real: str | None) -> str | None:
        if not real:
            return real
        return self.n.map.get(real) or self.n.session(real)

    def session(self, s: dict) -> dict:
        out = {**s, "name": self.name(s.get("name")), "repo": self.n.repo(s.get("repo")),
               "parent": self.name(s.get("parent")), "ticket": None, "branch": None}  # fmt: skip
        if s.get("role") == "item" and s.get("name"):
            out["ticket"] = self.n.ticket(s["name"])
            out["branch"] = out["name"]
        if "blurb" in s:
            out["blurb"] = _blurb(s.get("blurb"))
        return out

    def item(self, it: dict) -> dict:
        shown = self.name(it.get("item"))
        flags = {
            f: {"on": bool((it.get(f) or {}).get("on")), "why": _flag_why(f, bool((it.get(f) or {}).get("on")))}
            for f in ("needs_you", "problem")
        }  # fmt: skip
        return {**it, "item": shown, "name": shown, "repo": self.n.repo(it.get("repo")),
                "branch": shown, "ticket": self.n.ticket(it.get("item") or ""),
                "note": _note(it.get("note"), self.n), "blurb": _blurb(it.get("blurb")), **flags}  # fmt: skip

    def run(self, r: dict) -> dict:
        """A reviewer run or an answer to one: the branch is shown as its session, as on a card."""
        shown = self.name(r.get("session"))
        # A final review's run may have no session.
        branch = r.get("branch") and (shown or self.name(r["branch"]))
        out = {**r, "session": shown, "branch": branch}
        return {**out, "repo": self.n.repo(r["repo"])} if "repo" in r else out

    def sender(self, real: str | None) -> str | None:
        """A review's hand-back is from its run, whose id names nobody."""
        return real if real and real.startswith(SENDER) else self.name(real)

    def send(self, s: dict) -> dict:
        return {**s, "from": self.sender(s.get("from")), "to": self.name(s.get("to")),
                "text": _send_text(s.get("label"), s.get("text"))}  # fmt: skip

    def snapshot(self, e: dict) -> dict:
        return {**e, "sessions": [self.session(s) for s in e.get("sessions", [])],
                "items": [self.item(i) for i in e.get("items", [])],
                "sends": [self.send(s) for s in e.get("sends", [])],
                "review_runs": [self.run(r) for r in e.get("review_runs", [])]}  # fmt: skip

    def event(self, e: dict) -> dict:
        k = e["type"]
        if k in _WHOLE:
            return getattr(self, _WHOLE[k])(e)
        if k == "session":
            if e.get("state") == "gone":
                return {**e, "name": self.name(e.get("name"))}
            return self.session(e)
        if k == "stage":
            return {**e, "item": self.name(e["item"]), "note": _note(e.get("note"), self.n)}
        if k == "flag":
            out = {
                **e,
                "item": self.name(e["item"]),
                "why": _flag_why(e["flag"], bool(e.get("on"))),
            }
            return {k: v for k, v in out.items() if k not in _FLAG_REAL}
        if k == "blurb":
            return {**e, "name": self.name(e["name"]), "text": _blurb(e.get("text"))}
        if k == "review":
            return {**e, "item": self.name(e["item"]), "reviewer": self.name(e.get("reviewer"))}
        if k in ("send_end", "review_run_end"):  # an id, counts and fixed words
            return e
        return {"v": e.get("v"), "t": e.get("t"), "type": k}  # an unknown kind: nothing of it


def scrub(
    events: list[dict], given: dict[str, str] | None = None
) -> tuple[list[dict], dict[str, str]]:
    """The events with every name invented and free text gone, and the name map used."""
    namer = Namer(given)
    _learn(events, namer)
    s = Scrubber(namer)
    return [s.event(e) for e in events], dict(namer.map)


def _ends_and_runs(e: dict) -> list[str | None]:
    """The names in an event's sends, reviewer runs and answers to reviews."""
    k = e["type"]
    sends = e.get("sends", []) if k == "snapshot" else [e] if k == "send" else []
    runs = e.get("review_runs", []) if k == "snapshot" else []
    if k in ("review_run", "review_answer"):
        runs = [e]
    ends = [x.get(end) for x in sends for end in ("from", "to")]
    return [n for n in ends if not str(n or "").startswith(SENDER)] + [
        x.get(part) for x in runs for part in ("session", "repo", "branch")
    ]


def originals(events: list[dict]) -> set[str]:
    """Every real name a recording holds (to check none survive a scrub)."""
    out: set[str] = set()

    def add(*vals):
        out.update(v for v in vals if isinstance(v, str) and v)

    for e in events:
        k = e["type"]
        for s in e.get("sessions", []) if k == "snapshot" else [e] if k == "session" else []:
            add(s.get("name"), s.get("repo"), s.get("parent"), s.get("branch"), s.get("ticket"))
        for i in e.get("items", []) if k == "snapshot" else []:
            add(i.get("item"), i.get("repo"), i.get("branch"), i.get("ticket"))
            needs = i.get("needs_you") or {}
            add(needs.get("review"), *(needs.get("attach") or []))
        add(*_ends_and_runs(e))
        if k in ("stage", "flag", "review"):
            add(e.get("item"), e.get("reviewer"), e.get("review"), *(e.get("attach") or []))
            if k == "stage" and str(e.get("note") or "").startswith("ship/"):
                add(e.get("note"))
        if k == "blurb":
            add(e.get("name"))
    return out


def scrub_file(src: Path, dst: Path, map_file: Path | None = None) -> dict:
    given = json.loads(map_file.read_text()) if map_file else None
    if given is not None and not (
        isinstance(given, dict)
        and all(isinstance(k, str) and isinstance(v, str) for k, v in given.items())
    ):
        raise ValueError("--map must be a JSON object of names to names")
    events = [json.loads(line) for line in src.read_text().splitlines() if line.strip()]
    out, used = scrub(events, given)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("".join(json.dumps(e, separators=(",", ":")) + "\n" for e in out))
    text = dst.read_text().lower()
    left = sorted(
        n for n in originals(events) if n.lower() in text and used.get(n, "").lower() != n.lower()
    )
    return {"events": len(out), "names": len(used), "left": left}
