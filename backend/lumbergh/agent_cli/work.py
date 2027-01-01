"""`lb stage` says where a piece of work stands; `lb answer` passes on Billy's answer to a
review loop; `lb work record` saves the work feed.

`lb stage <session> <stage>` (or `lb stage <stage>` from inside a session, which reads
$LUMBERGH_SESSION) stores the stage with the session. The board shows it while it is
fresh. `--note` becomes the card's line, `--needs-you` puts it in the Needs you column, and
each `--attach` (a mock, a screenshot) goes with that ask in the event feed.

`lb work record <file.jsonl>` writes the board's event feed (GET /api/work/events) to a
file, one event per line, starting with the snapshot, until Ctrl-C or --seconds. The
board's replay loads such a file.
"""

import json
import os
import subprocess
import threading
import time
from pathlib import Path

import httpx

from lumbergh import agent_token
from lumbergh.agent_cli.main import _COMMAND_HELP, BASE, _emit, _err, _request
from lumbergh.agent_cli.toon import render_object
from lumbergh.work_state import STAGES

_STAGE_HELP = _COMMAND_HELP["stage"]
_ANSWER_HELP = _COMMAND_HELP["answer"]
_WORK_HELP = _COMMAND_HELP["work"]


def _attached(flags: dict) -> list[str] | int:
    """The full paths of the --attach files, or the exit code of the error printed."""
    paths = [Path(p).expanduser().absolute() for p in flags.get("--attach", [])]
    if paths and not flags.get("--needs-you"):
        return _err("--attach goes with --needs-you", _STAGE_HELP, 2)
    for path in paths:
        if not path.is_file():
            return _err(f"no file at {path}", _STAGE_HELP, 2)
    return [str(p) for p in paths]


def run_stage(positional: list, flags: dict) -> int:
    if len(positional) == 2:
        session, stage = positional
    elif len(positional) == 1 and os.environ.get("LUMBERGH_SESSION"):
        session, stage = os.environ["LUMBERGH_SESSION"], positional[0]
    else:
        return _err("give a session and a stage", _STAGE_HELP, 2)
    if stage not in STAGES:
        return _err(f"unknown stage `{stage}`", f"one of: {' '.join(STAGES)}", 2)
    attach = _attached(flags)
    if isinstance(attach, int):
        return attach
    body = {
        "stage": stage,
        "note": flags.get("--note"),
        "needs_you": flags.get("--needs-you"),
        "attach": attach,
    }
    resp = _request("POST", f"/api/sessions/{session}/stage", json=body, timeout=30)
    if resp.status_code >= 400:
        detail = resp.json().get("detail", {})
        msg = detail.get("error") if isinstance(detail, dict) else str(detail)
        return _err(msg or f"server said {resp.status_code}", _STAGE_HELP, 1)
    d = resp.json()
    pairs = [("session", d["session"]), ("stage", d["stage"])]
    if d.get("note"):
        pairs.append(("note", d["note"]))
    if d.get("needs_you"):
        pairs.append(("needs_you", d["needs_you"]))
    pairs.extend(("attach", path) for path in d.get("attach") or [])
    if d.get("review"):
        pairs.append(("review", d["review"]))
    _emit(render_object(pairs))
    return 0


def _tmux_session() -> str | None:
    """The tmux session this runs in, for one started without LUMBERGH_SESSION."""
    pane = os.environ.get("TMUX_PANE")
    if not pane:
        return None
    try:
        cmd = ["tmux", "display-message", "-p", "-t", pane, "#{session_name}"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=2, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def run_answer(positional: list, flags: dict) -> int:
    if len(positional) != 2:
        return _err("give a session and go, stop or pivot", _ANSWER_HELP, 2)
    session, what = positional
    cap = flags.get("--cap")
    try:
        dollars = float(cap.lstrip("$")) if cap is not None else None
    except ValueError:
        return _err(f"--cap takes dollars, not `{cap}`", _ANSWER_HELP, 2)
    body = {
        "answer": what,
        "note": flags.get("--note"),
        "cap": dollars,
        "as_session": os.environ.get("LUMBERGH_SESSION") or _tmux_session(),
    }
    resp = _request("POST", f"/api/sessions/{session}/answer", json=body, timeout=30)
    d = resp.json()
    if resp.status_code >= 400:
        detail = d.get("detail", {})
        msg = detail.get("error") if isinstance(detail, dict) else str(detail)
        return _err(msg or f"server said {resp.status_code}", _ANSWER_HELP, 1)
    pairs = [
        (k, d[k]) for k in ("session", "answer", "note", "cap", "by", "from", "did") if d.get(k)
    ]
    _emit(render_object(pairs))
    return 0


def run_backfill(flags: dict) -> int:
    """Rebuild events for a past range from disk (read only), and say what was guessed."""
    from lumbergh import work_backfill
    from lumbergh.constants import CONFIG_DIR

    since, out = flags.get("--since"), flags.get("--out")
    if not since or not out:
        return _err("--since and --out are required", _WORK_HELP, 2)
    try:
        start = work_backfill.parse_cli_time(since)
        until = flags.get("--until")
        end = work_backfill.parse_cli_time(until) if until else time.time()
    except ValueError as e:
        return _err(f"not a time: {e}", _WORK_HELP, 2)
    if end <= start:
        return _err("--until must be after --since", _WORK_HELP, 2)
    claude_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "projects"
    events, summary = work_backfill.backfill(
        start, end, config_dir=CONFIG_DIR, claude_dir=claude_dir, server=BASE
    )
    path = Path(out).expanduser()
    work_backfill.write(path, events)
    counts = " ".join(f"{k}={v}" for k, v in sorted(summary["counts"].items()))
    unread = summary.get("comms_error")
    pairs = [
        ("file", str(path)),
        ("window", work_backfill.describe_window(start, end)),
        ("events", summary["events"]),
        ("counts", counts),
        ("transcripts", ",".join(summary["transcripts"]) or "none"),
        ("no_transcript", ",".join(summary["no_transcript_receivers"]) or "none"),
        ("comms_from_server", f"not read: {unread}" if unread else summary["comms_from_server"]),
        ("ship_tags", ",".join(summary["tags"]) or "none"),
        ("guessed", len(summary["guessed"])),
    ]
    _emit(render_object(pairs))
    for g in summary["guessed"]:
        _emit(f"  guessed: {g}")
    return 0


def run_scrub(src: str, dst: str, flags: dict) -> int:
    """Write a copy of a recording with invented names and no free text."""
    from lumbergh import work_scrub

    source, target = Path(src).expanduser(), Path(dst).expanduser()
    if not source.is_file():
        return _err(f"no file at {source}", _WORK_HELP, 2)
    if target.resolve() == source.resolve():
        return _err("write the scrubbed copy to another file", _WORK_HELP, 2)
    map_file = Path(flags["--map"]).expanduser() if flags.get("--map") else None
    if map_file and target.resolve() == map_file.resolve():
        return _err("write the scrubbed copy to another file than the map", _WORK_HELP, 2)
    try:
        result = work_scrub.scrub_file(source, target, map_file)
    except (OSError, ValueError) as e:
        return _err(str(e), _WORK_HELP, 2)
    pairs = [("file", str(target)), ("events", result["events"]), ("names", result["names"]),
             ("originals_left", ",".join(result["left"]) or "none")]  # fmt: skip
    _emit(render_object(pairs))
    return 1 if result["left"] else 0


def run_work(positional: list, flags: dict) -> int:
    if positional == ["backfill"]:
        return run_backfill(flags)
    if len(positional) == 3 and positional[0] == "scrub":
        return run_scrub(positional[1], positional[2], flags)
    if len(positional) != 2 or positional[0] != "record":
        return _err("usage", _WORK_HELP, 2)
    path = Path(positional[1]).expanduser()
    seconds = flags.get("--seconds")
    try:
        limit = float(seconds) if seconds else None
    except ValueError:
        return _err(f"--seconds takes a number, not `{seconds}`", _WORK_HELP, 2)
    deadline = time.monotonic() + limit if limit else None
    result = _record(path, deadline)
    if isinstance(result, int):
        return result
    count, stopped = result
    pairs = [("file", str(path)), ("events", count)]
    if stopped:
        pairs.append(("stopped", stopped))
    _emit(render_object(pairs))
    return 0 if not stopped else 1


def _write_events(resp: httpx.Response, out, stop: threading.Event, count: list[int]) -> None:
    for line in resp.iter_lines():
        if stop.is_set():
            return
        if line.startswith("data: "):
            event = json.loads(line[len("data: ") :])
            try:
                out.write(json.dumps(event, separators=(",", ":")) + "\n")
                out.flush()
            except ValueError:  # the recording ended and closed the file under this line
                return
            count[0] += 1


def _record(path: Path, deadline: float | None) -> tuple[int, str | None] | int:
    """Stream the feed into ``path``: (events written, why it stopped early or None), or
    the exit code of an error already printed."""
    headers = {
        "X-Lumbergh-Agent-Token": agent_token.read_token() or "",
        "Accept": "text/event-stream",
    }
    count = [0]
    errors: list[BaseException] = []
    stop = threading.Event()
    with httpx.stream(
        "GET", f"{BASE}/api/work/events", headers=headers, timeout=httpx.Timeout(10, read=60)
    ) as resp:
        # Only a server that answered gets the file: opening it first emptied an
        # existing recording whenever the server was down or refused.
        if resp.status_code >= 400:
            return _err(f"server said {resp.status_code}", _WORK_HELP, 1)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w") as out:

            def read() -> None:
                try:
                    _write_events(resp, out, stop, count)
                except (httpx.HTTPError, httpx.StreamError) as e:
                    errors.append(e)

            # Read in a thread, so --seconds ends the recording on time: a quiet feed
            # sends a line only every 15s, and a blocked read can't be interrupted.
            reader = threading.Thread(target=read, daemon=True)
            reader.start()
            try:
                while reader.is_alive():
                    left = deadline - time.monotonic() if deadline else 1.0
                    if left <= 0:
                        break
                    reader.join(min(left, 1.0))
            except KeyboardInterrupt:
                pass  # Ctrl-C is how a recording without --seconds ends
            finally:
                stop.set()
    if errors:
        if count[0] == 0:
            raise errors[0]
        return count[0], f"the stream ended: {type(errors[0]).__name__}"
    return count[0], None
