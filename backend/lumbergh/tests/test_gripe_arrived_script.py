"""local/friction/lb-gripe-arrived, run against stand-ins for tmux, lb-read and lb-send: every
gripe gets a ticket, a failing gripe ends up stuck without blocking the others, and a
friction session whose Claude exited is restarted."""

import hashlib
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "local" / "friction" / "lb-gripe-arrived"
GOOD = "20261218-100000-aaaa"
BAD = "20261218-090000-bbbb"  # older, so it comes first


def _exe(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


@pytest.fixture
def world(tmp_path):
    home, bindir, inbox = tmp_path / "home", tmp_path / "bin", tmp_path / "home" / "lb-inbox"
    (home / ".config" / "lumbergh").mkdir(parents=True)
    (home / ".config" / "lumbergh" / "agent-token").write_text("tok\n")
    workdir = home / "friction"
    (workdir / "local" / "friction").mkdir(parents=True)
    (workdir / "local" / "friction" / "prompt.md").write_text("job\n")
    bindir.mkdir()
    log = tmp_path / "calls.log"
    pane = tmp_path / "pane"  # what the friction pane is running
    pane.write_text("claude")
    _exe(
        bindir / "tmux",
        f'echo "tmux $*" >> {log}\n'
        f'case "$1" in display-message) cat {pane};; send-keys) echo claude > {pane};; esac\n',
    )
    _exe(bindir / "lb-read", 'echo "$1: idle for 3s"\n')
    # lb-send: refuses the BAD gripe (session ends in error, exit 2); writes the ticket
    # for any other gripe, the way the friction session would.
    _exe(
        bindir / "lb-send",
        f'echo "lb-send $*" >> {log}\n'
        f'case "$2" in */{BAD}/*) echo "lb-send: ended blocked" >&2; exit 2;; esac\n'
        'case "$2" in *gripes/*) id=$(echo "$2" | sed "s#.*gripes/\\([^/]*\\)/.*#\\1#")\n'
        f'  printf "{{\\"id\\": \\"$id\\"}}" > {inbox}/tickets/$id.json; printf "# Make the header brighter [S]\\n\\nbody\\n" > {inbox}/tickets/$id.md;; esac\n',
    )
    todos = []

    class Api(BaseHTTPRequestHandler):
        def do_POST(self):
            todos.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for gid in (GOOD, BAD):
        (inbox / "gripes" / gid).mkdir(parents=True)
    env = {
        "HOME": str(home),
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "LB_FRICTION_DIR": str(workdir),
        "LB_INBOX": str(inbox),
        "LB_TODO_REPO": str(home),
        "LUMBERGH_URL": f"http://127.0.0.1:{server.server_port}",
        "LB_GRIPE_POLL": "0",
    }
    yield {"env": env, "inbox": inbox, "log": log, "todos": todos, "pane": pane}
    server.shutdown()


def _run(world):
    return subprocess.run(
        ["bash", str(SCRIPT)], env=world["env"], capture_output=True, text=True, timeout=120
    )


def test_a_failing_gripe_is_tried_once_a_run_then_shown_to_billy(world):
    r = _run(world)
    state, tickets = world["inbox"] / ".state", world["inbox"] / "tickets"
    assert (tickets / f"{GOOD}.md").exists()  # it does not block the next
    assert len((state / f"{BAD}.tries").read_text().splitlines()) == 1, r.stderr
    # Its todo is lb-gripe-land's job: this script only marks the ticket as written.
    assert (state / f"{GOOD}.todo").exists()
    assert world["todos"] == []
    _run(world)  # minutes later: what stopped it may still be there
    assert len((state / f"{BAD}.tries").read_text().splitlines()) == 1
    for _ in range(3):
        os.utime(state / f"{BAD}.tries", (1, 1))  # an hour on
        _run(world)
    assert len((state / f"{BAD}.tries").read_text().splitlines()) == 3
    assert (state / f"{BAD}.stuck").exists()
    stand_in = (tickets / f"{BAD}.md").read_text()
    assert stand_in.startswith(f"# A gripe that got no ticket ({BAD[-4:]})")
    assert f"/gripes/{BAD}/" in stand_in
    (tickets / f"{BAD}.md").unlink()  # one marked stuck before it got a ticket at all
    _run(world)
    assert (tickets / f"{BAD}.md").exists()
    assert not (state / f"{BAD}.mark").exists()  # so it waits for him


def test_each_gripe_starts_from_a_cleared_conversation(world):
    _run(world)
    sends = [line for line in world["log"].read_text().splitlines() if line.startswith("lb-send")]
    handed = [i for i, line in enumerate(sends) if "gripes/" in line]
    assert handed
    assert all(sends[i - 1].endswith("/clear") for i in handed)


def test_a_session_whose_claude_exited_gets_claude_started_again(world):
    world["pane"].write_text("bash")
    _run(world)
    assert "tmux send-keys -t =friction: claude Enter" in world["log"].read_text()
    assert (world["inbox"] / "tickets" / f"{GOOD}.md").exists()


def test_the_start_mark_is_kept_out_of_the_sessions_reach(world):
    _run(world)
    state = world["inbox"] / ".state"
    assert (state / f"{GOOD}.mark").read_text() == f'{{"id": "{GOOD}"}}'
    ticket = (world["inbox"] / "tickets" / f"{GOOD}.md").read_bytes()
    assert (state / f"{GOOD}.mark.sum").read_text().strip() == hashlib.sha256(ticket).hexdigest()
    # A later session rewriting this gripe's files changes nothing that is read.
    (world["inbox"] / "tickets" / f"{GOOD}.json").write_text("{}")
    (state / f"{GOOD}.todo").unlink()
    _run(world)
    assert (state / f"{GOOD}.mark").read_text() == f'{{"id": "{GOOD}"}}'


def test_files_written_for_a_gripe_never_handed_over_are_not_its_mark(world):
    """One gripe's session writing another, still waiting, gripe's ticket and mark."""
    (world["inbox"] / "tickets").mkdir(exist_ok=True)
    (world["inbox"] / "tickets" / f"{GOOD}.md").write_text("# Forged [S]\n")
    (world["inbox"] / "tickets" / f"{GOOD}.json").write_text("{}")
    _run(world)
    assert not (world["inbox"] / ".state" / f"{GOOD}.mark").exists()
