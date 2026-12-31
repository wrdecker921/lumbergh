"""`lb stage` says where a piece of work stands; `lb work record` saves the work feed.

`lb stage <session> <stage>` (or `lb stage <stage>` from inside a session, which reads
$LUMBERGH_SESSION) stores the stage with the session. The board shows it while it is
fresh. `--note` becomes the card's line, `--needs-you` puts it in the Needs you column.

`lb work record <file.jsonl>` writes the board's event feed (GET /api/work/events) to a
file, one event per line, starting with the snapshot, until Ctrl-C or --seconds. The
board's replay loads such a file.
"""

import json
import os
import threading
import time
from pathlib import Path

import httpx

from lumbergh import agent_token
from lumbergh.agent_cli.main import _COMMAND_HELP, BASE, _emit, _err, _request
from lumbergh.agent_cli.toon import render_object
from lumbergh.work_state import STAGES

_STAGE_HELP = _COMMAND_HELP["stage"]
_WORK_HELP = _COMMAND_HELP["work"]


def run_stage(positional: list, flags: dict) -> int:
    if len(positional) == 2:
        session, stage = positional
    elif len(positional) == 1 and os.environ.get("LUMBERGH_SESSION"):
        session, stage = os.environ["LUMBERGH_SESSION"], positional[0]
    else:
        return _err("give a session and a stage", _STAGE_HELP, 2)
    if stage not in STAGES:
        return _err(f"unknown stage `{stage}`", f"one of: {' '.join(STAGES)}", 2)
    body = {"stage": stage, "note": flags.get("--note"), "needs_you": flags.get("--needs-you")}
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
    _emit(render_object(pairs))
    return 0


def run_work(positional: list, flags: dict) -> int:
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
            out.write(json.dumps(event, separators=(",", ":")) + "\n")
            out.flush()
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
