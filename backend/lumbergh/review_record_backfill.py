"""Review records for changes from before review_record kept them, rebuilt from what is on
disk: best effort, read only, and whatever can't be told is null.

- Each ship in ship-log.jsonl is a change: its tag and time, and from git its size, first
  commit, ticket and fix commits. Its final reviews are the receipts in ship-reviews whose
  tree is that of a commit it shipped (a receipt keeps only the last review of each tree),
  with the cost, tokens and times of the reviewer run in reviews/runs that wrote it, where
  one is kept. Its neon rounds are the diffs a session left for neon
  (``<name>-r<N>.diff``) named after its branch or ticket, in the days before the ship.
- Each run of reviews in reviews/log.jsonl of one session over one base is a change with no
  ship on record (most are of other repos), with what became of each finding where the
  session answered.

Nothing of what a review or an answer says is kept, and no file name: the review files are
read only for the severity of each finding.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from lumbergh import review_record as rr

NEON_DAYS = 3
KEPT_BRANCHES = ("my-local-changes", "dev", "main")
_NEON = re.compile(r"^(?P<name>.+?)(?:-r(?P<round>\d+))?\.diff$")


def default_neon_dir() -> Path:
    return Path.home() / "projects" / "lumbergh-worktrees" / "rev-lumbergh" / "reviews"


def _jsonl(path: Path) -> list[dict]:
    out: list[dict] = []
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _key(*parts: str) -> str:
    return "backfill-" + hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]


def backfill(
    since: float, config_dir: Path, repo_dir: str, neon_dir: Path | None = None
) -> list[dict]:
    neon = _neon_files(neon_dir) if neon_dir else []
    records: list[dict] = []
    ships = [
        s
        for s in _jsonl(config_dir / "ship-log.jsonl")
        if s.get("state") == "shipped" and (s.get("at") or 0) >= since and s.get("to")
    ]
    runs = _final_runs(config_dir / "reviews" / "runs")
    receipts = config_dir / "ship-reviews"
    records.extend(
        _from_ship(ship, receipts, runs, neon, repo_dir)
        for ship in sorted(ships, key=lambda s: s["at"])
    )
    logged = _from_log(config_dir / "reviews", since)
    records.extend(_not_on_record(logged, records, repo_dir, rr.every()))
    for r in records:
        r.pop("_range", None)
    records.sort(key=lambda r: r.get("ready_at") or r.get("shipped_at") or "")
    for r in records:
        r["totals"] = rr.totals(r)
    return records


# -- ships ---------------------------------------------------------------------------------


def _final_runs(where: Path) -> list[dict]:
    found = []
    for path in sorted(where.glob("*.json")) if where.is_dir() else []:
        record = _json(path)
        if isinstance(record, dict) and (record.get("start") or {}).get("reviewer") == "final":
            found.append(record)
    return found


def _neon_files(where: Path) -> list[dict]:
    found = []
    for path in sorted(where.glob("*.diff")) if where.is_dir() else []:
        m = _NEON.match(path.name)
        if m:
            found.append(
                {
                    "name": m.group("name").lower(),
                    "round": int(m.group("round") or 1),
                    "at": path.stat().st_mtime,
                    "taken": False,
                }
            )
    return found


def _branch_of_ship(repo_dir: str, before: str | None, target: str) -> str | None:
    """The branch that was shipped: the one at the shipped commit, or the only one whose tip
    the ship brought."""
    names = rr._git_out(
        repo_dir,
        "for-each-ref",
        "--format=%(refname:lstrip=2)",
        "--points-at",
        target,
        "refs/heads",
    ).split()
    names = [n for n in names if n not in KEPT_BRANCHES and not n.startswith("rollback/")]
    if len(names) == 1:
        return names[0]
    if before and not names:
        every = rr._git_out(
            repo_dir, "for-each-ref", "--format=%(objectname) %(refname:lstrip=2)", "refs/heads"
        )
        inside = []
        for line in every.splitlines():
            sha, _, name = line.partition(" ")
            if name in KEPT_BRANCHES or name.startswith("rollback/") or sha == before:
                continue
            if rr._ancestor(repo_dir, sha, target) and not rr._ancestor(repo_dir, sha, before):
                inside.append(name)
        if len(inside) == 1:
            return inside[0]
    return None


def _heads(record: dict) -> set[str]:
    return {h[:12] for r in record.get("reviews") or [] if (h := r.get("head"))}


def _not_on_record(
    logged: list[dict], ships: list[dict], repo_dir: str, live: list[dict]
) -> list[dict]:
    """The log's changes that are not on record already. Reviews the log shares by commit with
    a live record are that record's (the loop that wrote the log wrote it too), and are left
    out; those at a commit a backfilled ship brought join that ship's record."""
    seen = {h for rec in live if not rec.get("backfilled") for h in _heads(rec)}
    left = []
    for rec in logged:
        rec["reviews"] = [r for r in rec["reviews"] if (r.get("head") or "")[:12] not in seen]
        if not rec["reviews"]:
            continue
        ship = next((s for s in ships if _heads(rec) & s.get("_range", set())), None)
        if ship is None:
            left.append(rec)
            continue
        ship["reviews"] = sorted(
            ship["reviews"] + rec["reviews"],
            key=lambda r: r.get("started_at") or r.get("ended_at") or "",
        )
        ship["answers"] += rec["answers"]
        starts = [r.get("started_at") or r.get("ended_at") for r in ship["reviews"]]
        ship["ready_at"] = min((s for s in starts if s), default=None)
        if ship.get("_before"):
            rr.measure(ship, repo_dir, ship["_before"], ship["_target"])
    for s in ships:
        s.pop("_before", None)
        s.pop("_target", None)
    return left


def _from_ship(
    ship: dict, receipts: Path, runs: list[dict], neon: list[dict], repo_dir: str
) -> dict:
    from lumbergh import review_repos

    before, target, tag = ship.get("from"), ship["to"], ship.get("tag") or ""
    record = rr.new(_key("ship", tag, target), Path(review_repos.repo_of(repo_dir)).name, None)
    record["backfilled"] = True
    commits = rr._git_out(
        repo_dir, "log", "--format=%H %T", f"{before}..{target}" if before else target
    )
    by_tree: dict[str, str] = {}
    for line in commits.splitlines():
        sha, _, tree = line.partition(" ")
        by_tree.setdefault(tree, sha)
    # what log reviews may join it by (_not_on_record); dropped before it is written
    record["_range"] = {line[:12] for line in commits.splitlines()}
    record["_before"], record["_target"] = before, target
    reviews: list[dict] = []
    for tree, sha in by_tree.items():
        got = rr.receipt_review(receipts / tree)
        if got is None or (rr.epoch(got["ended_at"]) or 0) > ship["at"]:
            continue
        got["head"] = sha[:12]
        reviews.append(got)
    _match_runs(reviews, runs)
    branch = next((r.pop("_branch") for r in reviews if r.get("_branch")), None)
    for r in reviews:
        r.pop("_branch", None)
    record["branch"] = branch or _branch_of_ship(repo_dir, before, target)
    record["ticket"] = rr.ticket_of(record["branch"])
    reviews.extend(_runs_of(record["branch"], runs, ship["at"]))
    reviews.extend(_neon_of(record, neon, ship["at"]))
    reviews.sort(key=lambda r: r.get("started_at") or r.get("ended_at") or "")
    record["reviews"] = reviews
    starts = [r.get("started_at") or r.get("ended_at") for r in reviews]
    record["ready_at"] = min((s for s in starts if s), default=None)
    record["shipped_at"], record["ship_tag"] = rr.iso(ship["at"]), tag or None
    record["closed"], record["closed_at"] = "shipped", rr.iso(ship["at"])
    if before:
        rr.measure(record, repo_dir, before, target)
    return record


def _match_runs(reviews: list[dict], runs: list[dict], slack: float = 180) -> None:
    """The reviewer run that wrote each receipt, where reviews/runs still keeps it: the one
    that ended closest to it, the closest pair first, so none takes another's."""
    pairs = []
    for i, review in enumerate(reviews):
        end = rr.epoch(review["ended_at"]) or 0
        for j, run in enumerate(runs):
            took = (run.get("end") or {}).get("duration_s")
            if run.get("_taken") or took is None:
                continue
            apart = abs((run.get("at") or 0) + took - end)
            if apart <= slack:
                pairs.append((apart, i, j))
    matched = set()
    for _apart, i, j in sorted(pairs):
        if i in matched or runs[j].get("_taken"):
            continue
        matched.add(i)
        runs[j]["_taken"] = True
        _take_run(reviews[i], runs[j])


def _take_run(review: dict, run: dict) -> None:
    told = run["end"]
    review["run_id"] = run.get("run_id")
    review["model"] = run["start"].get("model") or review["model"]
    review["started_at"] = rr.iso(run.get("at"))
    review["duration_s"] = told["duration_s"]
    for k in ("cost_usd", "tokens_in", "tokens_out"):
        review[k] = told.get(k) if told.get(k) is not None else review.get(k)
    review["_branch"] = run["start"].get("branch")


def _runs_of(branch: str | None, runs: list[dict], shipped: float) -> list[dict]:
    """Final reviews of the branch whose receipt a later review of the same tree replaced."""
    found = []
    for run in runs:
        told, start = run.get("end"), run.get("start") or {}
        if run.get("_taken") or not told or not branch or start.get("branch") != branch:
            continue
        if not (run.get("at") or 0) <= shipped:
            continue
        run["_taken"] = True
        found.append(
            rr.new_review(
                "final",
                run_id=run.get("run_id"),
                model=start.get("model"),
                started_at=rr.iso(run.get("at")),
                ended_at=rr.iso((run.get("at") or 0) + (told.get("duration_s") or 0)),
                **{k: told.get(k) for k in ("duration_s", "state", "verdict", "must_fix",
                                            "nits", "cost_usd", "tokens_in", "tokens_out")},
            )
        )  # fmt: skip
    return found


def _named_after(diff: str, branch: str | None, ticket: str | None) -> bool:
    """A neon diff is named after the branch (or its last part, or the end of it) or ticket."""
    if ticket and re.match(rf"{re.escape(ticket.lower())}(?!\d)", diff):
        return True
    if not branch:
        return False
    tail = branch.lower().rsplit("/", 1)[-1]
    return diff == tail or tail.endswith(f"-{diff}") or diff.startswith(f"{tail}-")


def _neon_of(record: dict, neon: list[dict], shipped: float) -> list[dict]:
    found = []
    for diff in neon:
        if diff["taken"] or not _named_after(diff["name"], record["branch"], record["ticket"]):
            continue
        if not shipped - NEON_DAYS * 86400 <= diff["at"] <= shipped:
            continue
        diff["taken"] = True
        found.append(rr.new_review("neon", model="neon", round=diff["round"],
                                   started_at=rr.iso(diff["at"])))  # fmt: skip
    return found


# -- reviews/log.jsonl -----------------------------------------------------------------------


def _loop_paths(reviews_dir: Path) -> dict[str, dict]:
    """The review files each kept loop handed back, with the loop they are of."""
    found = {}
    for path in sorted((reviews_dir / "loops").glob("*.json")):
        loop = _json(path)
        if isinstance(loop, dict):
            for r in loop.get("rounds") or []:
                if r.get("path"):
                    found[r["path"]] = loop
    return found


def _severities(path: str | None) -> dict[str, str | None]:
    from lumbergh import review

    try:
        text = Path(path).read_text() if path else ""
    except OSError:
        return {}
    return {f["id"]: f["severity"] for f in review.parse_findings(text)}


def _outcome(said: dict) -> tuple[str | None, str | None]:
    verdict = said.get("verdict")
    if verdict == "confirmed":
        shas = rr._SHA.findall(str(said.get("evidence") or ""))
        return "fixed", (shas[-1] if shas else None)
    if verdict == "wrong":
        return "rejected", None
    return ("deferred", None) if verdict else (None, None)


def _round_of(loop: dict | None, path: str | None) -> int | None:
    rounds = (loop or {}).get("rounds") or []
    return next((r.get("round") for r in rounds if r.get("path") == path), None)


def _from_log(reviews_dir: Path, since: float) -> list[dict]:
    entries = _jsonl(reviews_dir / "log.jsonl")
    loops = _loop_paths(reviews_dir)
    answers = {e.get("path"): e for e in entries if e.get("event") == "answered"}
    groups: dict[tuple, dict] = {}
    for e in entries:
        if e.get("event") or not e.get("state"):
            continue
        at = rr.epoch(e.get("at"))
        if at is None or at < since:
            continue
        base, _, head = (e.get("range") or "").partition("..")
        repo, session = e.get("repo") or "", e.get("session") or ""
        record = groups.get((repo, session, base))
        if record is None:
            record = groups[(repo, session, base)] = rr.new(
                _key("log", repo, session, base), repo or None, None
            )
            record["backfilled"], record["session"] = True, session or None
            record["ticket"] = rr.ticket_of(repo) or rr.ticket_of(session)
        loop = loops.get(e.get("path") or "")
        counts = e.get("findings") or {}
        took = e.get("duration_s")
        sev = _severities(e.get("path"))
        said = {a.get("id"): a for a in (answers.get(e.get("path")) or {}).get("answers") or []}
        findings = []
        for fid in e.get("finding_ids") or []:
            outcome, commit = _outcome(said[fid]) if fid in said else (None, None)
            findings.append(
                {"id": fid, "severity": sev.get(fid), "outcome": outcome, "commit": commit}
            )
        record["reviews"].append(
            rr.new_review(
                "loop" if loop else "single",
                model=(loop or {}).get("model"),
                round=_round_of(loop, e.get("path")),
                started_at=rr.iso(at - took) if took is not None else None,
                ended_at=rr.iso(at),
                duration_s=took,
                state="done" if e.get("state") == "ready" else e.get("state"),
                verdict=e.get("verdict"),
                must_fix=sum(counts.get(k) or 0 for k in ("blocker", "should", "verify"))
                if counts
                else None,
                nits=counts.get("nit") if counts else None,
                cost_usd=e.get("cost_usd"),
                head=head or None,
                findings=findings,
            )
        )
        if loop:
            record["_loop"] = loop
    out = []
    for record in groups.values():
        loop = record.pop("_loop", None)
        for a in (loop or {}).get("answers") or []:
            at, waited_from = rr.epoch(a.get("at")), rr.epoch((loop or {}).get("finished_at"))
            waited = at - waited_from if at and waited_from and at > waited_from else None
            record["answers"].append(
                {"answer": a.get("answer"), "at": a.get("at"), "waited_s": waited}
            )
        starts = [r.get("started_at") or r.get("ended_at") for r in record["reviews"]]
        record["ready_at"] = min((s for s in starts if s), default=None)
        out.append(record)
    return out


def write(path: Path, records: list[dict]) -> None:
    """Into a new file: FileExistsError when there is one at ``path``."""
    for r in records:
        r["totals"] = rr.totals(r)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in records))


def save_new(records: list[dict]) -> tuple[int, int]:
    """Add each, never over one that is there, nor a second record of a ship that has one:
    (added, already there). Never at a record's open name, so nothing writes it again."""
    added = kept = 0
    d = rr.records_dir()
    with rr._locked():
        tags = {t for r in rr.every() if (t := r.get("ship_tag"))}
        for r in records:
            if r.get("ship_tag") in tags:  # that ship is on record already
                kept += 1
                continue
            try:
                rr._write(d / f"{r['key']}-backfill.json", r, exclusive=True)
                added += 1
            except FileExistsError:
                kept += 1
    return added, kept
