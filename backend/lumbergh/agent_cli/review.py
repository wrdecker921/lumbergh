"""`lb review`: the durable review record of each change (lumbergh.review_record).

`lb review stats` prints a line per change and the averages. A session records what
Lumbergh does not see by itself: `lb review outcome` says what became of a final review's
finding once it is fixed or rejected, and `lb review neon` records a neon round. `lb review
backfill` rebuilds records for older changes from the logs, into a file, read only.

These read and write the files directly, so they work with the server down.
"""

import json
import os
import time
from pathlib import Path

from lumbergh.agent_cli.main import _COMMAND_HELP, _emit, _err
from lumbergh.agent_cli.toon import render_object

_HELP = _COMMAND_HELP["review"]


def _int(flags: dict, name: str) -> int | str | None:
    v = flags.get(name)
    if v is None:
        return None
    try:
        n = int(v)
    except ValueError:
        return f"{name} takes a whole number, not `{v}`"
    return n if n >= 0 else f"{name} takes a whole number, not `{v}`"


def run_stats(flags: dict) -> int:
    from lumbergh import review_record

    extra = [Path(flags["--from"]).expanduser()] if flags.get("--from") else []
    for path in extra:
        if not path.is_file():
            return _err(f"no file at {path}", _HELP, 2)
    records = review_record.every(extra)
    if flags.get("--json"):
        _emit(json.dumps({"changes": records, "averages": review_record.averages(records)}))
        return 0
    if not records:
        _emit("no review records yet")
        return 0
    _emit(review_record.table(records))
    return 0


def run_outcome(positional: list, flags: dict) -> int:
    from lumbergh import review_record

    if len(positional) != 3:
        return _err("usage", _HELP, 2)
    try:
        number = int(positional[1])
    except ValueError:
        return _err(f"name the finding by its number, not `{positional[1]}`", _HELP, 2)
    try:
        item = review_record.outcome(os.getcwd(), number, positional[2], flags.get("--commit"))
    except review_record.RecordError as e:
        return _err(str(e), _HELP, 1)
    _emit(render_object([(k, item.get(k) or "-") for k in ("id", "severity", "outcome", "commit")]))
    return 0


def run_neon(positional: list, flags: dict) -> int:
    from lumbergh import review_record

    if len(positional) != 3:
        return _err("usage", _HELP, 2)
    try:
        round_no = int(positional[1])
    except ValueError:
        return _err(f"the round is a number, not `{positional[1]}`", _HELP, 2)
    verdict = positional[2].upper().replace("-", " ").replace("_", " ")
    if verdict not in ("SHIP", "DO NOT SHIP"):
        return _err("the verdict is SHIP or DO-NOT-SHIP", _HELP, 2)
    got: dict[str, int | None] = {}
    for name in ("--must-fix", "--nits", "--seconds"):
        n = _int(flags, name)
        if isinstance(n, str):
            return _err(n, _HELP, 2)
        got[name] = n
    try:
        review = review_record.neon(
            os.getcwd(), round_no, verdict, got["--must-fix"], got["--nits"], got["--seconds"]
        )
    except review_record.RecordError as e:
        return _err(str(e), _HELP, 1)
    _emit(render_object([("recorded", f"neon r{round_no}"), ("verdict", review["verdict"])]))
    return 0


def run_backfill(flags: dict) -> int:
    from lumbergh import review_record, review_record_backfill, review_repos, work_backfill
    from lumbergh.constants import CONFIG_DIR

    since, out = flags.get("--since"), flags.get("--out")
    if not since or not out:
        return _err("--since and --out are required", _HELP, 2)
    try:
        start = work_backfill.parse_cli_time(since)
    except ValueError as e:
        return _err(f"not a time: {e}", _HELP, 2)
    if start >= time.time():
        return _err("--since must be in the past", _HELP, 2)
    path = Path(out).expanduser()
    if path.resolve().parent == review_record.records_dir().resolve():
        return _err("write the backfill somewhere other than the records folder", _HELP, 2)
    taken = f"{path} is there already: nothing written; name a new file, or move that one away"
    if path.exists():
        return _err(taken, None, 2)
    neon = Path(flags["--neon-dir"]).expanduser() if flags.get("--neon-dir") else None
    repo = review_repos.repo_of(str(Path(__file__).resolve().parents[3]))
    records = review_record_backfill.backfill(
        start, CONFIG_DIR, repo, neon or review_record_backfill.default_neon_dir()
    )
    try:
        review_record_backfill.write(path, records)
    except FileExistsError:  # made while the records were being rebuilt
        return _err(taken, None, 2)
    pairs = [("file", str(path)), ("changes", len(records))]
    if flags.get("--save"):
        added, kept = review_record_backfill.save_new(records)
        pairs += [("saved", added), ("already_there", kept)]
    _emit(render_object(pairs))
    return 0


def run(positional: list, flags: dict) -> int:
    what = positional[0] if positional else ""
    if what == "stats" and len(positional) == 1:
        return run_stats(flags)
    if what == "outcome":
        return run_outcome(positional, flags)
    if what == "neon":
        return run_neon(positional, flags)
    if what == "backfill" and len(positional) == 1:
        return run_backfill(flags)
    return _err("usage", _HELP, 2)
