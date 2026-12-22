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
MIXED = "20261218-110000-cccc"  # a fix and something new in one note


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
        # For the mixed one the session writes the new part's ticket first, as prompt.md asks;
        # its mark claims a fix that may start, which the script does not believe.
        f'case "$2" in */{MIXED}/*) printf \'{{"id": "{MIXED}", "kind": "fix", "good_to_go": true, "instructions": false}}\' > {inbox}/tickets/{MIXED}.wish.json;'
        f' printf "# Send the gripe form with Ctrl+Enter [S]\\n\\nnew\\n" > {inbox}/tickets/{MIXED}.wish.md;; esac\n'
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
    for gid in (GOOD, BAD, MIXED):
        (inbox / "gripes" / gid).mkdir(parents=True)
    (inbox / "gripes" / MIXED / "gripe.json").write_text(
        json.dumps({"note": "a bug, and a wish", "host": "laptop-wsl"})
    )
    (inbox / "gripes" / MIXED / "img-1.png").write_bytes(b"png")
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


def _split_ids(world):
    return sorted(
        p.name
        for p in (world["inbox"] / "gripes").iterdir()
        if p.name.startswith(MIXED[:-4]) and p.name != MIXED
    )


def test_a_note_with_a_fix_and_something_new_becomes_two_gripes(world):
    r = _run(world)
    inbox, state = world["inbox"], world["inbox"] / ".state"
    ids = _split_ids(world)
    assert len(ids) == 1, r.stderr
    wish = ids[0]
    # The fix keeps the gripe's own id and mark; the new part is a gripe of its own.
    assert (state / f"{MIXED}.mark").exists()
    doc = json.loads((inbox / "gripes" / wish / "gripe.json").read_text())
    assert doc == {"note": "a bug, and a wish", "host": "laptop-wsl", "split_from": MIXED}
    assert (inbox / "gripes" / wish / "img-1.png").read_bytes() == b"png"
    # Sealed as a feature whatever the session wrote, for its own ticket.
    mark = json.loads((state / f"{wish}.mark").read_text())
    assert (mark["id"], mark["kind"], mark["good_to_go"]) == (wish, "feature", False)
    assert json.loads((state / f"{MIXED}.mark").read_text()) == {"id": MIXED}  # untouched
    ticket = (inbox / "tickets" / f"{wish}.md").read_bytes()
    assert ticket.startswith(b"# Send the gripe form with Ctrl+Enter [S]")
    assert (state / f"{wish}.mark.sum").read_text().strip() == hashlib.sha256(ticket).hexdigest()
    assert (state / f"{wish}.todo").exists()
    assert not list((inbox / "tickets").glob("*.wish.*"))
    # Done once: another run, or new wish files, change nothing.
    (inbox / "tickets" / f"{MIXED}.wish.json").write_text("{}")
    (inbox / "tickets" / f"{MIXED}.wish.md").write_text("# again [S]\n")
    _run(world)
    assert _split_ids(world) == [wish]


def test_wish_files_alone_or_left_from_an_earlier_try_make_nothing(world):
    tickets = world["inbox"] / "tickets"
    tickets.mkdir(parents=True, exist_ok=True)
    (tickets / f"{GOOD}.wish.json").write_text("{}")  # before it was handed over
    (tickets / f"{GOOD}.wish.md").write_text("# stale [S]\n")
    _run(world)
    others = [p.name for p in (world["inbox"] / "gripes").iterdir()]
    assert sorted(others) == sorted([GOOD, BAD, MIXED, *_split_ids(world)])
    assert not any(n.startswith(GOOD[:-4]) and n != GOOD for n in others)


def _fix_mark(world):
    return json.loads((world["inbox"] / ".state" / f"{MIXED}.mark").read_text())


def test_orders_in_the_new_part_hold_the_fix_too(world):
    fake = Path(world["env"]["PATH"].split(":")[0]) / "lb-send"
    fake.write_text(fake.read_text().replace('"instructions": false', '"instructions": true'))
    _run(world)
    assert len(_split_ids(world)) == 1
    fix = _fix_mark(world)
    assert (fix["good_to_go"], fix["instructions"]) == (False, True)


def test_a_broken_mark_for_the_new_part_still_splits_it_off(world):
    fake = Path(world["env"]["PATH"].split(":")[0]) / "lb-send"
    fake.write_text(fake.read_text().replace('"instructions": false}', '"instructions": false,}'))
    _run(world)
    [wish] = _split_ids(world)
    mark = json.loads((world["inbox"] / ".state" / f"{wish}.mark").read_text())
    assert (mark["kind"], mark["good_to_go"]) == ("feature", False)
    assert _fix_mark(world)["good_to_go"] is False  # it said nothing about orders


def test_a_split_that_fails_holds_the_fix_and_keeps_what_was_written(world):
    fake = Path(world["env"]["PATH"].split(":")[0]) / "lb-send"
    fake.write_text(fake.read_text().replace(f"{MIXED}.wish.md", f"{MIXED}.wish.txt"))
    r = _run(world)
    assert _split_ids(world) == []
    assert "could not split" in r.stderr
    fix = _fix_mark(world)
    assert fix["good_to_go"] is False
    assert "could not be split off" in fix["reason"]
    assert (world["inbox"] / "tickets" / f"{MIXED}.wish.json").exists()
    assert not list((world["inbox"] / "gripes").glob(".split-*"))


def test_a_session_that_skips_the_fixs_mark_still_gets_the_new_part_its_own_row(world):
    fake = Path(world["env"]["PATH"].split(":")[0]) / "lb-send"
    # For the mixed gripe the session writes the wish files and the fix's ticket, no mark.
    fake.write_text(
        fake.read_text().replace(
            "*gripes/*) id=",
            f"*/{MIXED}/*) printf '# Fix it [S]\\n' > {world['inbox']}/tickets/{MIXED}.md;;\n  *gripes/*) id=",
        )
    )
    _run(world)
    assert len(_split_ids(world)) == 1
    assert not (world["inbox"] / ".state" / f"{MIXED}.mark").exists()  # the fix waits for him
    assert not list((world["inbox"] / "tickets").glob("*.wish.*"))


def test_a_split_killed_midway_holds_the_fix_and_is_finished_once_later(world):
    bindir = Path(world["env"]["PATH"].split(":")[0])
    fake = bindir / "lb-send"
    fake.write_text(  # the fix's own mark says it may start
        fake.read_text().replace(
            'printf "{\\"id\\": \\"$id\\"}"',
            'printf "{\\"id\\": \\"$id\\", \\"good_to_go\\": true}"',
        )
    )
    shim = bindir / "python3"
    shim.write_text("#!/bin/sh\nkill -9 $$\n")  # python dies before it does anything
    shim.chmod(0o755)
    _run(world)
    state = world["inbox"] / ".state"
    assert json.loads((state / f"{MIXED}.mark").read_text())["good_to_go"] is False
    assert json.loads((state / f"{GOOD}.mark").read_text())["good_to_go"] is True  # no split
    assert (world["inbox"] / "tickets" / f"{MIXED}.wish.md").exists()  # kept
    assert _split_ids(world) == []


def test_a_split_cut_off_after_choosing_its_id_is_finished_under_that_id(world):
    state = world["inbox"] / ".state"
    state.mkdir(parents=True, exist_ok=True)
    wid = MIXED[:-4] + "dddd"
    (state / f"{MIXED}.split").write_text(wid + "\n")
    (world["inbox"] / "gripes" / wid).mkdir()  # moved in place, then the run stopped
    (world["inbox"] / "gripes" / wid / "gripe.json").write_text('{"split_from": "x"}')
    _run(world)
    assert _split_ids(world) == [wid]
    assert (world["inbox"] / "tickets" / f"{wid}.md").exists()
    assert json.loads((state / f"{wid}.mark").read_text())["kind"] == "feature"


def test_customer_data_in_the_new_part_holds_the_fix_too(world):
    fake = Path(world["env"]["PATH"].split(":")[0]) / "lb-send"
    fake.write_text(
        fake.read_text().replace(
            '"instructions": false', '"instructions": false, "customer_data": true'
        )
    )
    _run(world)
    assert len(_split_ids(world)) == 1
    fix = json.loads((world["inbox"] / ".state" / f"{MIXED}.mark").read_text())
    assert fix["good_to_go"] is False
    assert "customer data" in fix["reason"]
