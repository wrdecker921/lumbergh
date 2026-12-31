"""local/friction/lb-gripe-land against real git repos: a finished gripe worker's branch is
tested and merged into dev, its todo says where it stands, and undo takes it back out.

The repo is a small one made here: dev checked out in one worktree, each gripe's branch
in its own. lb-read, the checks and the todo API are stand-ins; git is real.
"""

import hashlib
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "local" / "friction" / "lb-gripe-land"
A = "20261218-100000-aaaa"
B = "20261218-110000-bbbb"


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


class Todos:
    """The /api/bill/todos/upsert endpoint, keyed by marker like the real one."""

    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.review_busy = False
        self.gripes_on = True
        self.written: list[str] = []  # every todo text, in order
        self.launch = lambda _gid: None  # what POST /api/gripe/<id>/launch does
        self.launched: list[str] = []
        self.on_close = lambda: None  # what DELETE /api/sessions/<name> does
        self.closed: list[str] = []
        self.down = False  # the dev backend is away: every write fails
        self.server = HTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def _handler(self):
        todos = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if todos.down:
                    self.send_response(500)
                    self.end_headers()
                    return
                if self.path.endswith("/launch"):
                    gid = self.path.split("/")[3]
                    todos.launched.append(gid)
                    if todos.launch(gid) is False:
                        self.send_response(409)
                        self.end_headers()
                        self.wfile.write(b'{"detail": "no worktree for you"}')
                        return
                    self._send({})
                    return
                created = body["marker"] not in todos.rows
                row = todos.rows.setdefault(body["marker"], {"done": False})
                todos.written.append(body["text"])
                if body.get("done") is not None:
                    row["done"] = body["done"]
                row.update(text=body["text"], description=body["description"])
                self._send({"todo": row, "created": created})

            def do_DELETE(self):
                todos.closed.append(self.path)
                todos.on_close()
                self._send({})

            def do_GET(self):
                self._send(
                    {
                        "sessions": [],
                        "busy": todos.review_busy,
                        "loop": False,
                        "local": todos.gripes_on,
                    }
                )

            def _send(self, payload):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def log_message(self, *_a):
                pass

        return H

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def of(self, gid):
        """The gripe's todo: its marker is the "Ticket: <path>" line."""
        return next(r for m, r in self.rows.items() if m.endswith(f"/tickets/{gid}.md"))


@pytest.fixture
def world(tmp_path):
    home = tmp_path / "home"
    (home / ".config" / "lumbergh").mkdir(parents=True)
    (home / ".config" / "lumbergh" / "agent-token").write_text("tok\n")
    inbox = home / "lb-inbox"
    for d in ("tickets", "results", "requests"):
        (inbox / d).mkdir(parents=True)
    main = tmp_path / "repo"
    git(tmp_path, "init", "-q", "-b", "main", str(main))
    git(main, "config", "user.email", "t@t")
    git(main, "config", "user.name", "t")
    (main / "backend" / "lumbergh").mkdir(parents=True)
    (main / "backend" / "lumbergh" / "app.py").write_text("x = 1\n")
    (main / "frontend" / "src").mkdir(parents=True)
    (main / "frontend" / "src" / "ui.ts").write_text("export const y = 1\n")
    git(main, "add", "-A")
    git(main, "commit", "-qm", "base")
    git(main, "branch", "dev")
    git(main, "branch", "prod")  # prod's branch, read only
    dev = tmp_path / "dev"
    git(main, "worktree", "add", "-q", str(dev), "dev")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    busy = tmp_path / "busy"  # worker sessions named in this file are still working
    busy.write_text("")
    (bindir / "lb-read").write_text(
        f"""#!/bin/sh
if grep -qx "gone $1" {busy}; then
  echo 'lb-read: HTTP 404 on /x: {{"detail": {{"error": "no session named"}}}}' >&2; exit 1
fi
grep -qx "blocked $1" {busy} && echo "$1: blocked for 900s" && exit
grep -qx "$1" {busy} && echo "$1: working for 3s" || echo "$1: idle for 9s"
"""
    )
    (bindir / "lb-read").chmod(0o755)
    (bindir / "tmux").write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/tmux.log\n')
    (bindir / "tmux").chmod(0o755)
    restarts = tmp_path / "restarts"
    todos = Todos()
    fail = tmp_path / "fail-tests"
    checks = {
        "backend/": [["sh", "-c", f'[ -e {fail} ] && {{ echo "1 failed"; exit 1; }}; exit 0'], "."],
    }
    env = {
        "HOME": str(home),
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "LB_INBOX": str(inbox),
        "LB_DEV_TREE": str(dev),
        "LB_TODO_REPO": str(dev),
        "LUMBERGH_URL": todos.url,
        "LB_DEV_API": todos.url,
        "LB_PROD_API": "http://127.0.0.1:9",  # never the real one; off, unless a test says so
        "LB_DEV_RESTART": f"sh -c 'echo x >> {restarts}'",
        "LB_GRIPE_CHECKS": json.dumps(checks),
        "LB_GRIPE_REST_POLL": "0",
        "LB_PROD_REF": "prod",
        "LB_GRIPE_SCRATCH": str(tmp_path / "scratch"),
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    w = {
        "env": env,
        "inbox": inbox,
        "main": main,
        "dev": dev,
        "tmp": tmp_path,
        "todos": todos,
        "busy": busy,
        "fail": fail,
        "restarts": restarts,
    }
    yield w
    todos.server.shutdown()


def ticket(w, gid, title="Make the header brighter", size="S"):
    (w["inbox"] / "tickets" / f"{gid}.md").write_text(f"# {title} [{size}]\n\nbody\n")


def worker(w, gid, path="backend/lumbergh/app.py", text="x = 2\n", branch=None):
    """A gripe worker's branch off dev with one commit, in its own worktree."""
    branch = branch or f"gripe/{gid}"
    tree = w["tmp"] / branch.replace("/", "-")
    if not tree.exists():
        git(w["main"], "worktree", "add", "-q", "-b", branch, str(tree), "dev")
    (tree / path).write_text(text)
    git(tree, "commit", "-qam", f"fix {gid}")
    return tree


def result(w, gid, summary="Header is brighter", how="Open the dashboard; the title is white"):
    path = w["inbox"] / "results" / f"{gid}.json"
    path.write_text(json.dumps({"summary": summary, "how_to_check": how, "status": "done"}))
    stamp = path.stat().st_mtime + 1  # a later write is a new result even within a second
    os.utime(path, (stamp, stamp))


def land(w, *args):
    r = subprocess.run(
        ["python3", str(SCRIPT), *args], env=w["env"], capture_output=True, text=True, timeout=120
    )
    assert r.returncode == 0, r.stderr
    return r


def dev_log(w):
    return git(w["dev"], "log", "--format=%s", "-5")


def test_a_ticket_alone_is_a_held_todo(world):
    ticket(world, A)
    land(world)
    todo = world["todos"].of(A)
    assert todo["text"] == "Gripe, needs Billy [S]: Make the header brighter"
    assert f"tickets/{A}.md" in todo["description"]


def test_a_launched_worker_shows_as_working_until_it_is_done(world):
    ticket(world, A)
    worker(world, A)
    land(world)
    assert world["todos"].of(A)["text"].startswith("Working on gripe [S]")
    assert "Merge" not in dev_log(world)


def test_a_finished_worker_is_tested_merged_and_ready_to_try(world):
    ticket(world, A)
    worker(world, A)
    result(world, A, how="Open the dashboard; <b>the title</b> is white\nrm -rf /")
    land(world)
    assert dev_log(world).splitlines()[0] == f"Merge gripe/{A} into dev for Billy to try"
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 2\n"
    todo = world["todos"].of(A)
    assert todo["text"] == "Ready to try [S]: Make the header brighter"
    assert "What changed: Header is brighter" in todo["description"]
    # The worker's words are one plain line: no line breaks smuggled in.
    assert "To check: Open the dashboard; <b>the title</b> is white rm -rf /" in todo["description"]
    assert world["restarts"].read_text() == "x\n"  # backend changed: dev restarted once


def test_a_worker_still_working_is_not_merged(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    world["busy"].write_text(f"gripe-{A}\n")
    land(world)
    assert "Merge" not in dev_log(world)
    world["busy"].write_text("")
    land(world)
    assert "Merge" in dev_log(world)


def test_failing_tests_leave_dev_alone_and_say_why(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    world["fail"].touch()
    land(world)
    assert "Merge" not in dev_log(world)
    todo = world["todos"].of(A)
    assert todo["text"].startswith("Needs a look [S]")
    assert "tests failed" in todo["description"]
    assert "1 failed" in todo["description"]


def test_a_conflict_leaves_dev_clean_and_says_which_files(world):
    ticket(world, A)
    ticket(world, B)
    worker(world, A, text="x = 'a'\n")
    worker(world, B, text="x = 'b'\n")
    result(world, A)
    result(world, B)
    land(world)
    assert world["todos"].of(A)["text"].startswith("Ready to try")
    b = world["todos"].of(B)
    assert b["text"].startswith("Needs a look")
    assert "did not merge cleanly: backend/lumbergh/app.py" in b["description"]
    assert not git(world["dev"], "status", "--porcelain")  # the merge was aborted


def test_two_finishing_together_both_land_with_one_restart(world):
    ticket(world, A)
    ticket(world, B)
    worker(world, A, path="backend/lumbergh/app.py", text="x = 2\n")
    worker(world, B, path="frontend/src/ui.ts", text="export const y = 2\n")
    result(world, A)
    result(world, B)
    land(world)
    log = dev_log(world)
    assert f"Merge gripe/{A}" in log
    assert f"Merge gripe/{B}" in log
    assert world["restarts"].read_text() == "x\n"


def test_a_frontend_only_gripe_does_not_restart_dev(world):
    ticket(world, B)
    worker(world, B, path="frontend/src/ui.ts", text="export const y = 2\n")
    result(world, B)
    land(world)
    assert "Merge" in dev_log(world)
    assert not world["restarts"].exists()


def test_undo_takes_it_back_out_and_a_follow_up_lands_again(world):
    ticket(world, A)
    tree = worker(world, A)
    result(world, A)
    land(world)
    (world["inbox"] / "requests" / f"{A}.undo").touch()
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"
    assert dev_log(world).splitlines()[0].startswith("Revert")
    todo = world["todos"].of(A)
    assert todo["text"].startswith("Needs a look")
    assert "taken back out of dev" in todo["description"]
    assert not (world["inbox"] / "requests" / f"{A}.undo").exists()
    # Billy talks to the session; it commits again and writes a new result.
    (tree / "backend" / "lumbergh" / "app.py").write_text("x = 3\n")
    git(tree, "commit", "-qam", "follow-up")
    result(world, A, summary="Header is brighter, take two")
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 3\n"
    assert world["todos"].of(A)["text"].startswith("Ready to try")


def test_a_follow_up_commit_after_ready_lands_on_top(world):
    ticket(world, A)
    tree = worker(world, A)
    result(world, A)
    land(world)
    (tree / "backend" / "lumbergh" / "app.py").write_text("x = 5\n")
    git(tree, "commit", "-qam", "follow-up")
    result(world, A, summary="Even brighter")
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 5\n"
    assert "Even brighter" in world["todos"].of(A)["description"]


def test_a_dirty_dev_waits_without_losing_anything(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    (world["dev"] / "backend" / "lumbergh" / "app.py").write_text("x = 'local edit'\n")
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 'local edit'\n"
    assert "uncommitted" in world["todos"].of(A)["description"]
    git(world["dev"], "checkout", "--", ".")
    land(world)  # retried once dev is clean, without a new result
    assert world["todos"].of(A)["text"].startswith("Ready to try")


def test_a_ticked_gripe_is_kept_and_left_alone(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    world["todos"].of(A)["done"] = True  # Billy ticks it: keep
    land(world)
    world["todos"].rows.clear()  # dev's data copy refreshed from prod
    land(world)
    todo = world["todos"].of(A)
    assert todo["done"] is True
    assert todo["text"] == "Kept, ships next [S]: Make the header brighter"
    record = json.loads((world["inbox"] / ".state" / f"{A}.json").read_text())
    assert record["status"] == "kept"
    assert record["branch"] == f"gripe/{A}"
    land(world, "--mark-shipped")  # not in prod yet: stays kept
    assert world["todos"].of(A)["text"].startswith("Kept")
    git(world["main"], "branch", "-f", "prod", "dev")  # the ship that carried it
    land(world, "--mark-shipped")
    assert world["todos"].of(A)["text"].startswith("Shipped")
    assert json.loads((world["inbox"] / ".state" / f"{A}.json").read_text())["status"] == "shipped"


def test_ticking_a_gripe_before_anything_merged_drops_it(world):
    ticket(world, A)
    land(world)
    world["todos"].of(A)["done"] = True
    land(world)
    assert world["todos"].of(A)["text"].startswith("Dropped")
    worker(world, A)
    result(world, A)
    land(world)  # a dropped gripe is left alone
    assert "Merge" not in dev_log(world)


def test_todos_come_back_after_the_dev_data_is_refreshed(world):
    ticket(world, A)
    land(world)
    world["todos"].rows.clear()
    land(world, "--sync-only")
    assert world["todos"].of(A)["text"].startswith("Gripe, needs Billy")


def test_a_stuck_worker_says_so_and_nothing_merges(world):
    ticket(world, A)
    worker(world, A)
    path = world["inbox"] / "results" / f"{A}.json"
    path.write_text(json.dumps({"summary": "could not find the cause", "status": "stuck"}))
    land(world)
    assert "Merge" not in dev_log(world)
    assert "could not fix it: could not find the cause" in world["todos"].of(A)["description"]


def test_without_a_dev_worktree_it_does_nothing(world, tmp_path):
    world["env"]["LB_DEV_TREE"] = str(tmp_path / "nowhere")
    ticket(world, A)
    land(world)
    assert world["todos"].rows == {}


def test_todos_go_to_the_dev_instance_by_default(world):
    del world["env"]["LUMBERGH_URL"]  # only LB_DEV_API names the dev instance
    ticket(world, A)
    land(world)
    assert world["todos"].of(A)["text"].startswith("Gripe, needs Billy")


def test_an_undo_that_has_to_wait_is_not_forgotten(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    request = world["inbox"] / "requests" / f"{A}.undo"
    request.touch()
    (world["dev"] / "frontend" / "src" / "ui.ts").write_text("export const y = 'local edit'\n")
    land(world)
    assert request.exists()
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 2\n"
    git(world["dev"], "checkout", "--", ".")
    land(world)
    assert not request.exists()
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"


def test_a_second_undo_takes_out_the_first_version_too(world):
    ticket(world, A)
    tree = worker(world, A, path="frontend/src/ui.ts", text="export const y = 2\n")
    result(world, A)
    land(world)
    (world["inbox"] / "requests" / f"{A}.undo").touch()
    land(world)
    (tree / "backend" / "lumbergh" / "app.py").write_text("x = 3\n")
    git(tree, "commit", "-qam", "follow-up")
    result(world, A, summary="take two")
    land(world)
    assert (world["dev"] / "frontend" / "src" / "ui.ts").read_text() == "export const y = 2\n"
    (world["inbox"] / "requests" / f"{A}.undo").touch()
    land(world)
    assert (world["dev"] / "frontend" / "src" / "ui.ts").read_text() == "export const y = 1\n"
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"


def test_a_failed_re_land_leaves_dev_exactly_as_it_was(world):
    ticket(world, A)
    ticket(world, B)
    tree = worker(world, A)
    result(world, A)
    land(world)
    (world["inbox"] / "requests" / f"{A}.undo").touch()
    land(world)
    worker(world, B, path="frontend/src/ui.ts", text="export const y = 'b'\n")
    result(world, B)
    land(world)
    before = git(world["dev"], "rev-parse", "HEAD")
    # A's first version comes back cleanly, then its follow-up clashes with B.
    (tree / "frontend" / "src" / "ui.ts").write_text("export const y = 'a'\n")
    git(tree, "commit", "-qam", "follow-up")
    result(world, A, summary="take two")
    land(world)
    assert git(world["dev"], "rev-parse", "HEAD") == before
    assert not git(world["dev"], "status", "--porcelain")
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"
    assert world["todos"].of(A)["text"].startswith("Needs a look")


def test_a_gripe_outside_the_app_code_waits_for_billy(world):
    ticket(world, A)
    tree = worker(world, A)
    (tree / "local").mkdir()
    (tree / "local" / "tool.sh").write_text("echo hi\n")
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", "and a script")
    result(world, A)
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"
    todo = world["todos"].of(A)
    assert todo["text"].startswith("Needs a look")
    assert "only merge by hand: local/tool.sh" in todo["description"]


def test_the_tests_run_on_committed_work_only(world):
    """A worker's uncommitted fix must not make a broken commit pass."""
    world["env"]["LB_GRIPE_CHECKS"] = json.dumps(
        {"backend/": [["sh", "-c", "! grep -q broken backend/lumbergh/app.py"], "."]}
    )
    ticket(world, A)
    tree = worker(world, A, text="x = 'broken'\n")
    (tree / "backend" / "lumbergh" / "app.py").write_text("x = 2\n")  # fixed, but never committed
    result(world, A)
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"
    assert world["todos"].of(A)["text"].startswith("Needs a look")
    assert not list((world["tmp"] / "scratch").glob("*"))  # the throwaway tree is gone


def test_the_tests_see_dev_with_the_gripe_merged_in(world):
    world["env"]["LB_GRIPE_CHECKS"] = json.dumps(
        {
            "backend/": [
                ["sh", "-c", "grep -q b frontend/src/ui.ts && grep -q 2 backend/lumbergh/app.py"],
                ".",
            ]
        }
    )
    ticket(world, A)
    ticket(world, B)
    worker(world, A)  # branched off dev before B landed
    worker(world, B, path="frontend/src/ui.ts", text="export const y = 'b'\n")
    result(world, B)
    land(world)
    result(world, A)
    land(world)
    assert world["todos"].of(A)["text"].startswith("Ready to try")


def test_undo_is_offered_while_something_is_still_in_dev(world):
    ticket(world, A)
    tree = worker(world, A)
    result(world, A)
    land(world)
    world["fail"].touch()  # the follow-up fails its tests
    (tree / "backend" / "lumbergh" / "app.py").write_text("x = 3\n")
    git(tree, "commit", "-qam", "follow-up")
    result(world, A, summary="take two")
    land(world)
    todo = world["todos"].of(A)
    assert todo["text"].startswith("Needs a look")
    assert "In dev: yes" in todo["description"]
    assert "What changed:" in todo["description"]


def test_unticking_a_kept_gripe_brings_it_back(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    world["todos"].of(A)["done"] = True
    land(world)
    assert world["todos"].of(A)["text"].startswith("Kept")
    world["todos"].of(A)["done"] = False  # Billy changes his mind
    land(world)
    todo = world["todos"].of(A)
    assert todo["text"].startswith("Ready to try")
    assert "In dev: yes" in todo["description"]


def test_a_gripe_found_in_prod_is_shipped_by_its_gripe_line(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    world["todos"].of(A)["done"] = True
    land(world)
    # The ship squashed it into one commit on prod's branch, carrying its Gripe line.
    prod = world["tmp"] / "prod"
    git(world["main"], "worktree", "add", "-q", str(prod), "prod")
    (prod / "backend" / "lumbergh" / "app.py").write_text("x = 2\n")
    git(prod, "commit", "-qam", f"fix(header): brighter\n\nGripe: {A}")
    land(world)
    assert world["todos"].of(A)["text"].startswith("Shipped")


def test_an_unreadable_result_merges_nothing(world):
    ticket(world, A)
    worker(world, A)
    (world["inbox"] / "results" / f"{A}.json").write_text("{not json")
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"
    assert "could not be read" in world["todos"].of(A)["description"]


def test_an_error_from_lb_read_is_not_taken_for_a_finished_session(world):
    (world["tmp"] / "bin" / "lb-read").write_text(
        "#!/bin/sh\necho 'lb-read: HTTP 404 on /sessions: Not Found' >&2\nexit 1\n"
    )
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    assert world["todos"].of(A)["text"].startswith("Waiting to be tested")
    assert "Merge" not in dev_log(world)


def test_the_launch_nudge_is_cleared_once_the_branch_is_seen(world):
    ticket(world, A)
    (world["inbox"] / "requests" / f"{A}.launched").touch()
    worker(world, A)
    land(world)
    assert not (world["inbox"] / "requests" / f"{A}.launched").exists()


def test_mark_shipped_waits_for_a_running_pass(world):
    ticket(world, A)
    land(world)
    holder = subprocess.Popen(
        [
            "python3",
            "-c",
            "import fcntl,sys,time; f=open(sys.argv[1],'w'); fcntl.flock(f,fcntl.LOCK_EX); "
            "print('held', flush=True); time.sleep(1.5)",
            str(world["inbox"] / ".state" / "land.lock"),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout.readline().strip() == "held"
    r = land(world, "--mark-shipped")
    holder.wait()
    assert "waiting for the running pass" in r.stderr


def test_a_running_review_holds_the_dev_restart(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    world["todos"].review_busy = True  # a pull request review, tied to no session
    land(world)
    assert not world["restarts"].exists()
    world["todos"].review_busy = False
    land(world)
    assert world["restarts"].read_text().count("x") == 1


def test_the_same_work_lands_again_after_an_undo_and_undoes_again(world):
    """The worker writes its result again with no new commit: the undone version comes
    back once, and a second undo takes it out cleanly."""
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    (world["inbox"] / "requests" / f"{A}.undo").touch()
    land(world)
    result(world, A, summary="again")
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 2\n"
    assert world["todos"].of(A)["text"].startswith("Ready to try")
    record = json.loads((world["inbox"] / ".state" / f"{A}.json").read_text())
    assert len(record["merges"]) == len(set(record["merges"])) == 1
    (world["inbox"] / "requests" / f"{A}.undo").touch()
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"
    assert not (world["inbox"] / "requests" / f"{A}.undo").exists()


def choose(w, gid, choice):
    """As the page asks: Merge and Keep the first say which version they are about."""
    req = w["inbox"] / "requests" / f"{gid}.{choice}"
    about = choice in ("merge", "keep_first")
    req.write_text((record(w, gid).get("second") or {}).get("head", "") if about else "")


def record(w, gid):
    return json.loads((w["inbox"] / ".state" / f"{gid}.json").read_text())


def test_keep_and_un_keep_from_the_gripes_view_set_the_tick_to_match(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    assert record(world, A)["merged_at"]
    choose(world, A, "keep")
    land(world)
    todo = world["todos"].of(A)
    assert todo["done"] is True
    assert todo["text"].startswith("Kept")
    assert record(world, A)["kept_at"]
    land(world)  # stays kept: the tick it set is read back
    assert record(world, A)["status"] == "kept"
    choose(world, A, "unkeep")
    land(world)
    assert world["todos"].of(A)["done"] is False
    assert record(world, A)["status"] == "ready_to_try"
    assert "kept_at" not in record(world, A)
    assert not list((world["inbox"] / "requests").glob(f"{A}.*"))


def test_drop_from_the_gripes_view_only_with_nothing_in_dev(world):
    ticket(world, A)
    ticket(world, B)
    worker(world, B)
    result(world, B)
    land(world)
    choose(world, A, "drop")
    choose(world, B, "drop")  # B is in dev: Undo it first
    land(world)
    assert record(world, A)["status"] == "dropped"
    assert world["todos"].of(A)["done"] is True
    assert record(world, B)["status"] == "ready_to_try"
    choose(world, A, "unkeep")  # bring it back
    land(world)
    assert record(world, A)["status"] == "new"


def test_a_keep_survives_a_pass_where_the_todo_could_not_be_written(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    choose(world, A, "keep")
    world["todos"].down = True
    land(world)
    world["todos"].down = False
    land(world)
    assert record(world, A)["status"] == "kept"
    assert world["todos"].of(A)["done"] is True


def test_a_stale_todo_save_does_not_undo_a_choice_made_in_the_view(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    choose(world, A, "keep")
    land(world)
    world["todos"].of(A)["done"] = False  # another tab saves its old copy of the list
    land(world)
    assert record(world, A)["status"] == "kept"
    assert world["todos"].of(A)["done"] is True


def test_undo_waits_off_the_dev_branch_and_gives_up_on_a_rebuilt_dev(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    git(world["dev"], "checkout", "-q", "-b", "elsewhere")
    choose(world, A, "undo")
    land(world)
    assert "Revert" not in git(world["dev"], "log", "--format=%s", "-3")
    assert (world["inbox"] / "requests" / f"{A}.undo").exists()
    git(world["dev"], "checkout", "-q", "dev")
    git(world["dev"], "reset", "-q", "--hard", "HEAD~1")  # dev rebuilt without the merge
    land(world)
    assert "no longer in dev's history" in world["todos"].of(A)["description"]
    assert not (world["inbox"] / "requests" / f"{A}.undo").exists()


def test_one_gripes_error_does_not_stop_the_others(world):
    ticket(world, A)  # sorts first
    ticket(world, B)
    worker(world, B)
    result(world, B)
    state = world["inbox"] / ".state"
    state.mkdir(parents=True, exist_ok=True)
    (state / f"{A}.json").write_text(json.dumps({"status": "new", "id": A}))
    (world["inbox"] / "tickets" / f"{A}.md").chmod(0)  # reading it raises
    try:
        land(world)
    finally:
        (world["inbox"] / "tickets" / f"{A}.md").chmod(0o644)
    assert world["todos"].of(B)["text"].startswith("Ready to try")
    assert record(world, A)["why"].startswith("the gripe flow hit an error on it")
    land(world)  # the trouble is gone: so is the message
    assert not record(world, A)["why"]


def test_a_dropped_gripe_remembers_when(world):
    ticket(world, A)
    land(world)
    choose(world, A, "drop")
    land(world)
    first = record(world, A)["dropped_at"]
    land(world)
    assert record(world, A)["dropped_at"] == first


C = "20261218-050000-cccc"
D = "20261218-060000-dddd"
E = "20261218-230000-eeee"  # sorts last


def _finish_during_the_first_test(w, *names):
    """Checks that, on their first run, drop these waiting files into the inbox: what
    happens while the flow is busy testing another gripe. Each run is logged."""
    waiting = w["tmp"] / "later"
    waiting.mkdir(exist_ok=True)
    for name in names:
        (w["inbox"] / name).rename(waiting / name.replace("/", "__"))
    script = (
        f'echo run >> {w["tmp"]}/runs; for f in {waiting}/*; do [ -e "$f" ] || continue; '
        f"n=$(basename $f | sed 's#__#/#'); mv $f {w['inbox']}/$n; done"
    )
    w["env"]["LB_GRIPE_CHECKS"] = json.dumps({"backend/": [["sh", "-c", script], "."]})


def _runs(w):
    return (w["tmp"] / "runs").read_text().count("run")


def _many(w, *gids):
    """A gripe each, finished, changing a different line of its own file."""
    for gid in gids:
        ticket(w, gid, title=f"gripe {gid[-4:]}")
        tree = worker(w, gid)
        git(tree, "reset", "-q", "--hard", "HEAD~1")
        (tree / "backend" / "lumbergh" / f"f{gid[-4:]}.py").write_text("y = 1\n")
        git(tree, "add", "-A")
        git(tree, "commit", "-qm", f"fix {gid}")
        result(w, gid)


def test_three_that_finish_while_one_is_tested_are_tested_in_the_same_run(world):
    # D sorts last, so the pass has already gone past the other three when they finish.
    _many(world, A, B, C, D)
    _finish_during_the_first_test(world, *[f"results/{g}.json" for g in (A, B, C)])
    land(world)
    for gid in (A, B, C, D):
        assert world["todos"].of(gid)["text"].startswith("Ready to try")
        assert (world["dev"] / "backend" / "lumbergh" / f"f{gid[-4:]}.py").exists()
    assert _runs(world) == 4  # once each


def test_an_ask_made_while_a_gripe_is_tested_is_acted_on_in_the_same_run(world):
    _many(world, A, B)
    (world["inbox"] / "results" / f"{B}.json").rename(world["tmp"] / "b.json")
    land(world)
    (world["tmp"] / "b.json").rename(world["inbox"] / "results" / f"{B}.json")
    (world["inbox"] / "requests" / f"{A}.keep").touch()
    _finish_during_the_first_test(world, f"requests/{A}.keep")
    land(world)
    assert world["todos"].of(A)["text"].startswith("Kept")


def test_a_gripe_that_has_to_wait_does_not_keep_the_run_going(world):
    _many(world, A, B)
    world["busy"].write_text(f"gripe-{A}\n")  # wrote its result, still working
    r = land(world)  # returns at all: land() gives up after 120 s
    assert world["todos"].of(B)["text"].startswith("Ready to try")
    assert world["todos"].of(A)["text"].startswith("Waiting to be tested")
    assert r.returncode == 0
    (world["dev"] / "backend" / "lumbergh" / "app.py").write_text(
        "x = 'edit'\n"
    )  # now dev has edits
    world["busy"].write_text("")
    land(world)
    assert "uncommitted" in world["todos"].of(A)["description"]
    assert world["todos"].of(A)["text"].startswith("Needs a look")


def test_a_finished_gripe_says_it_waits_while_another_is_tested(world):
    _many(world, A, B)
    (world["inbox"] / "results" / f"{A}.json").rename(world["tmp"] / "a.json")
    (world["inbox"] / "results" / f"{B}.json").rename(world["tmp"] / "b.json")
    land(world)
    assert world["todos"].of(B)["text"].startswith("Working on gripe")
    (world["tmp"] / "a.json").rename(world["inbox"] / "results" / f"{A}.json")
    (world["tmp"] / "b.json").rename(world["inbox"] / "results" / f"{B}.json")
    world["todos"].written.clear()
    land(world)
    texts = world["todos"].written
    waiting = texts.index(f"Waiting to be tested [S]: gripe {B[-4:]}")
    assert waiting < texts.index(f"Ready to try [S]: gripe {A[-4:]}")
    assert texts[-1].startswith("Ready to try")


def test_a_gripe_sent_back_to_its_worker_waits_for_its_test_again(world):
    _many(world, A, B)
    world["fail"].touch()
    land(world)
    assert world["todos"].of(B)["text"].startswith("Needs a look")
    world["fail"].unlink()
    for gid in (A, B):
        tree = world["tmp"] / f"gripe-{gid}"
        (tree / "backend" / "lumbergh" / f"f{gid[-4:]}.py").write_text("y = 2\n")
        git(tree, "commit", "-qam", "again")
        result(world, gid)
    world["todos"].written.clear()
    land(world)
    assert f"Waiting to be tested [S]: gripe {B[-4:]}" in world["todos"].written
    assert world["todos"].of(B)["text"].startswith("Ready to try")


GOOD = {
    "kind": "fix",
    "size": "S",
    "good_to_go": True,
    "reason": "one button colour",
    "clear": True,
    "question": False,
    "removes": False,
    "instructions": False,
    "files": ["backend/lumbergh/app.py"],
}


def mark(w, gid, **changes):
    """The friction session's start mark, as lb-gripe-arrived kept it: a small, clear one
    unless changed. The gripe itself is there too."""
    state = w["inbox"] / ".state"
    state.mkdir(exist_ok=True)
    (state / f"{gid}.mark").write_text(json.dumps({"id": gid, **GOOD, **changes}))
    md = (w["inbox"] / "tickets" / f"{gid}.md").read_bytes()
    (state / f"{gid}.mark.sum").write_text(hashlib.sha256(md).hexdigest() + "\n")
    filed = w["inbox"] / "gripes" / gid
    filed.mkdir(parents=True, exist_ok=True)
    (filed / "gripe.json").write_text("{}")


def unmark(w, gid):
    (w["inbox"] / ".state" / f"{gid}.mark").unlink()


def starts(w):
    """Launching makes the worker's branch and folder, and its session is busy."""

    def launch(gid):
        tree = w["tmp"] / f"gripe-{gid}"
        git(w["main"], "worktree", "add", "-q", "-b", f"gripe/{gid}", str(tree), "dev")
        with w["busy"].open("a") as f:
            f.write(f"gripe-{gid}\n")

    w["todos"].launch = launch


def why(w, gid):
    r = record(w, gid)
    return r.get("queued") or r.get("held")


def test_a_small_clear_gripe_starts_by_itself(world):
    starts(world)
    ticket(world, A)
    mark(world, A)
    land(world)
    assert world["todos"].launched == [A]
    assert record(world, A)["status"] == "working"
    assert world["todos"].of(A)["text"].startswith("Working on gripe")
    land(world)
    assert world["todos"].launched == [A]  # once


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"good_to_go": False, "reason": "two ways to read it"}, "two ways to read it"),
        ({"good_to_go": "true"}, "one button colour"),
        ({"kind": None}, "one button colour"),
        ({"kind": "Fix", "reason": ""}, "something new"),
        ({"size": "M"}, "disagree about the size"),
        ({"clear": False}, "not fully clear"),
        ({"clear": 1}, "not fully clear"),
        ({"question": True}, "question for you"),
        ({"question": None}, "question for you"),
        ({"removes": True}, "removes a feature"),
        ({"instructions": True}, "reads like instructions"),
        ({"files": []}, "which files"),
        ({"files": "backend/lumbergh/app.py"}, "which files"),
        ({"files": ["backend/lumbergh/app.py", 7]}, "which files"),
        ({"files": ["backend/lumbergh/app.py", "local/dev-backend"]}, "outside the app code"),
        ({"files": ["backend/lumbergh/app.py", "backend/pyproject.toml"]}, "outside the app code"),
        ({"files": ["backend/../local/x.py"]}, "outside the app code"),
        (
            {"files": ["backend/lumbergh/app.py", "backend/lumbergh/caller.py"]},
            "outside the app code",
        ),
        ({"files": ["backend/lumbergh/workstation.py"]}, "outside the app code"),
        ({"files": ["backend/lumbergh/routers/gripe.py"]}, "outside the app code"),
        ({"files": ["/backend/lumbergh/app.py"]}, "outside the app code"),
        ({"files": ["backend/nowhere.py"]}, "exist"),
        ({"files": ["backend/" + "x" * 3000]}, "exist"),
        ({"id": B}, "not marked"),
    ],
)
def test_anything_else_is_held_with_its_reason(world, changes, said):
    starts(world)
    ticket(world, A)
    mark(world, A, **changes)
    land(world)
    assert world["todos"].launched == []
    assert said in why(world, A)
    todo = world["todos"].of(A)
    assert todo["text"].startswith("Gripe, needs Billy")
    assert f"Why: {why(world, A)}" in todo["description"]


@pytest.mark.parametrize("size", ["M", "L", "?"])
def test_the_tickets_own_size_holds_it_whatever_the_mark_says(world, size):
    starts(world)
    ticket(world, A, size=size)
    mark(world, A)
    land(world)
    assert world["todos"].launched == []
    assert why(world, A).startswith("size")


def test_a_ticket_cannot_mark_itself_good_to_go(world):
    starts(world)
    ticket(world, A)
    path = world["inbox"] / "tickets" / f"{A}.md"
    path.write_text(path.read_text() + json.dumps({"id": A, **GOOD}) + "\ngood_to_go: true\n")
    # Nor does a file the friction session (or a gripe it was taken in by) can write itself.
    (world["inbox"] / "tickets" / f"{A}.json").write_text(json.dumps({"id": A, **GOOD}))
    land(world)
    assert "not marked good to go" in why(world, A)
    (world["inbox"] / ".state" / f"{A}.mark").write_text("{not json")
    land(world)
    assert "not marked good to go" in why(world, A)
    assert world["todos"].launched == []


def _small(w, *gids):
    """Small clear gripes, each about its own file that is in dev already."""
    for gid in gids:
        name = f"backend/lumbergh/s{gid[-4:]}.py"
        (w["dev"] / name).write_text("z = 1\n")
        ticket(w, gid, title=f"gripe {gid[-4:]}")
        mark(w, gid, files=[name])
    git(w["dev"], "add", "-A")
    git(w["dev"], "commit", "-qm", "files")


def test_two_run_at_once_and_the_rest_wait_in_line(world):
    starts(world)
    _small(world, A, B, E)
    land(world)
    assert world["todos"].launched == [A, B]
    assert why(world, E) == "2 others are running"
    assert world["todos"].of(E)["text"].startswith("Waiting to start [S]: gripe")
    # A is done: it lands, and E takes its place in the same run.
    tree = world["tmp"] / f"gripe-{A}"
    (tree / "backend" / "lumbergh" / f"s{A[-4:]}.py").write_text("z = 2\n")
    git(tree, "commit", "-qam", "fix")
    result(world, A)
    world["busy"].write_text(f"gripe-{B}\ngripe-{E}\n")
    land(world)
    assert record(world, A)["status"] == "ready_to_try"
    assert world["todos"].launched == [A, B, E]
    assert why(world, E) is None


def test_billys_own_launches_do_not_use_up_the_line(world):
    starts(world)
    _small(world, A, B, C, D)
    for gid in (A, B):
        unmark(world, gid)
        world["todos"].launch(gid)  # he pressed Launch
    land(world)
    assert world["todos"].launched == [C, D]


def test_a_gripe_waits_for_an_unlanded_one_that_changes_the_same_file(world):
    starts(world)
    _small(world, A, B, E)
    mark(world, B, files=[f"backend/lumbergh/s{A[-4:]}.py", f"backend/lumbergh/s{B[-4:]}.py"])
    land(world)
    assert world["todos"].launched == [A, E]  # B does not hold the line up
    assert why(world, B) == f'after "gripe {A[-4:]}", which changes s{A[-4:]}.py too'
    choose(world, A, "drop")
    land(world)
    assert world["todos"].launched == [A, E, B]


def test_what_a_worker_really_changes_counts_not_only_what_its_ticket_named(world):
    starts(world)
    _small(world, A, B)
    unmark(world, A)
    world["todos"].launch(A)
    (world["tmp"] / f"gripe-{A}" / "backend" / "lumbergh" / f"s{B[-4:]}.py").write_text(
        "z = 9\n"
    )  # not committed
    land(world)
    assert world["todos"].launched == []
    assert "which changes" in why(world, B)


def test_a_launch_that_fails_is_tried_twice_then_held(world):
    world["todos"].launch = lambda _gid: False
    ticket(world, A)
    mark(world, A)
    land(world)
    assert world["todos"].of(A)["text"].startswith("Waiting to start")
    land(world)
    land(world)
    land(world)
    assert world["todos"].launched == [A, A]
    assert "could not start by itself" in why(world, A)
    assert "no worktree for you" in why(world, A)


def test_starting_by_itself_can_be_switched_off(world):
    starts(world)
    ticket(world, A)
    mark(world, A)
    switch = world["inbox"] / "no-auto-start"
    switch.touch()
    land(world)
    assert world["todos"].launched == []
    assert "switched off" in why(world, A)
    switch.unlink()
    land(world, "--sync-only")  # only rewrites todos: starts nothing
    assert world["todos"].launched == []
    land(world)
    assert world["todos"].launched == [A]


def test_drop_stops_a_worker_and_keeps_what_it_had(world):
    world["env"]["LB_PROD_API"] = world["env"]["LB_DEV_API"]
    starts(world)
    ticket(world, A)
    mark(world, A)
    land(world)
    (world["tmp"] / f"gripe-{A}" / "backend" / "lumbergh" / "app.py").write_text("x = 'half'\n")
    choose(world, A, "drop")
    land(world)
    assert record(world, A)["status"] == "dropped"
    assert f"kill-session -t =gripe-{A}" in (world["tmp"] / "tmux.log").read_text()
    assert (
        sum("kill-session" in x for x in (world["tmp"] / "tmux.log").read_text().splitlines()) == 1
    )
    # Dev forgets it and its folder; prod, which may have launched it, forgets it too.
    assert world["todos"].closed == [
        f"/api/sessions/gripe-{A}?cleanup_worktree=true",
        f"/api/sessions/gripe-{A}",
    ]
    assert not (world["tmp"] / f"gripe-{A}").exists()
    kept = git(world["main"], "branch", "--list", "gripe-stopped/*", "--format=%(refname:short)")
    assert git(world["main"], "show", f"{kept}:backend/lumbergh/app.py") == "x = 'half'"
    assert not git(world["main"], "branch", "--list", "gripe/*")
    choose(world, A, "unkeep")  # brought back: it waits for his Launch
    land(world)
    assert "you dropped it before" in why(world, A)
    assert world["todos"].launched == [A]


def test_a_worker_that_stopped_without_a_result_is_shown_and_frees_its_place(world):
    starts(world)
    _small(world, A, B, E)
    land(world)
    world["busy"].write_text(f"gripe-{B}\n")  # A asked something, or its session is gone
    path = world["inbox"] / ".state" / f"{A}.json"
    old = {**json.loads(path.read_text()), "started_at": time.time() - 600, "rest_since": 1.0}
    path.write_text(json.dumps(old))
    land(world)
    assert record(world, A)["status"] == "needs_a_look"
    assert "stopped without finishing" in record(world, A)["why"]
    assert world["todos"].launched == [A, B, E]


def test_a_worker_waiting_for_an_answer_says_so_and_frees_its_place(world):
    starts(world)
    _small(world, A, B, E)
    land(world)
    world["busy"].write_text(f"blocked gripe-{A}\ngripe-{B}\n")
    path = world["inbox"] / ".state" / f"{A}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "started_at": time.time() - 600}))
    land(world)
    assert world["todos"].launched == [A, B, E]  # its place is free at once
    assert record(world, A)["status"] == "working"  # and the row says so if it lasts
    path.write_text(json.dumps({**json.loads(path.read_text()), "rest_since": 1.0}))
    land(world)
    assert "waiting for an answer from you" in record(world, A)["why"]


def test_a_worker_busy_for_hours_does_not_hold_the_line(world):
    starts(world)
    ticket(world, A)
    mark(world, A)
    land(world)
    path = world["inbox"] / ".state" / f"{A}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "started_at": time.time() - 8000}))
    land(world)
    assert "still busy after two hours" in record(world, A)["why"]


def _stopped(w):
    names = git(w["main"], "branch", "--list", "gripe-stopped/*", "--format=%(refname:short)")
    return names.splitlines()


def test_drop_keeps_work_done_off_the_branch(world):
    starts(world)
    ticket(world, A)
    mark(world, A)
    land(world)
    tree = world["tmp"] / f"gripe-{A}"
    (tree / "backend" / "lumbergh" / "app.py").write_text("x = 'on the branch'\n")
    git(tree, "commit", "-qam", "on the branch")
    git(tree, "checkout", "-q", "--detach", "HEAD~1")  # in the middle of a rebase, say
    (tree / "backend" / "lumbergh" / "app.py").write_text("x = 'detached'\n")
    choose(world, A, "drop")
    land(world)
    assert record(world, A)["status"] == "dropped"
    kept = {git(world["main"], "show", f"{b}:backend/lumbergh/app.py") for b in _stopped(world)}
    assert kept == {"x = 'on the branch'", "x = 'detached'"}


def test_drop_of_a_worker_that_has_done_nothing_leaves_nothing_behind(world):
    starts(world)
    ticket(world, A)
    mark(world, A)
    land(world)

    def lumbergh_removes_folder_and_branch():
        git(world["main"], "worktree", "remove", "--force", str(world["tmp"] / f"gripe-{A}"))
        git(world["main"], "branch", "-D", f"gripe/{A}")

    world["todos"].on_close = lumbergh_removes_folder_and_branch
    choose(world, A, "drop")
    land(world)
    assert record(world, A)["status"] == "dropped"
    assert "branch" not in record(world, A)
    assert _stopped(world) == []
    choose(world, A, "unkeep")
    land(world)
    assert record(world, A)["status"] == "new"  # with Launch, not a dead end


def test_drop_never_touches_a_folder_that_is_not_the_workers(world):
    """The worker's folder is gone and its branch is checked out in the dev tree."""
    starts(world)
    ticket(world, A)
    mark(world, A)
    land(world)
    git(world["main"], "worktree", "remove", "--force", str(world["tmp"] / f"gripe-{A}"))
    git(world["dev"], "checkout", "-q", f"gripe/{A}")
    (world["dev"] / "backend" / "lumbergh" / "app.py").write_text("x = 'my edit'\n")
    choose(world, A, "drop")
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 'my edit'\n"
    assert record(world, A)["status"] == "working"
    assert "is checked out in" in record(world, A)["why"]  # the row says why
    assert (world["inbox"] / "requests" / f"{A}.drop").exists()  # and it is tried again


def test_a_failed_launch_that_left_a_branch_is_not_taken_for_a_worker(world):
    def broken(gid):
        git(world["main"], "branch", f"gripe/{gid}", "dev")
        world["busy"].write_text(f"gone gripe-{gid}\n")
        return False

    world["todos"].launch = broken
    ticket(world, A)
    mark(world, A)
    land(world)
    assert record(world, A)["status"] == "new"
    assert not git(world["main"], "branch", "--list", "gripe/*")
    land(world)
    assert world["todos"].launched == [A, A]


def test_billys_launch_at_the_same_moment_is_his_not_the_lines(world):
    def his(gid):
        tree = world["tmp"] / f"gripe-{gid}"
        git(world["main"], "worktree", "add", "-q", "-b", f"gripe/{gid}", str(tree), "dev")
        return False  # 409: a worker is already on it

    world["todos"].launch = his
    ticket(world, A)
    mark(world, A)
    land(world)
    assert record(world, A)["status"] == "working"
    assert "auto" not in record(world, A)


def test_a_dev_backend_that_is_off_costs_no_tries(world):
    starts(world)
    ticket(world, A)
    mark(world, A)
    up = world["env"]["LB_DEV_API"]
    world["env"]["LB_DEV_API"] = "http://127.0.0.1:9"
    for _ in range(3):
        land(world)
    assert why(world, A) == "the dev backend is not running, or has gripes switched off"
    world["env"]["LB_DEV_API"] = up
    land(world)
    assert world["todos"].launched == [A]


def test_a_dev_backend_with_gripes_switched_off_costs_no_tries(world):
    starts(world)
    ticket(world, A)
    mark(world, A)
    world["todos"].gripes_on = False
    for _ in range(3):
        land(world)
    assert "gripes switched off" in why(world, A)
    world["todos"].gripes_on = True
    land(world)
    assert world["todos"].launched == [A]


def test_a_ticket_changed_afterwards_or_with_no_gripe_behind_it_is_held(world):
    starts(world)
    for gid in (A, B):
        ticket(world, gid)
        mark(world, gid)
    ticket(world, A, title="Something else entirely")
    (world["inbox"] / "gripes" / B / "gripe.json").unlink()
    land(world)
    assert "changed after" in why(world, A)
    assert "no gripe behind" in why(world, B)
    assert world["todos"].launched == []


def test_a_drop_made_while_the_line_moves_is_respected(world):
    starts(world)
    _small(world, A, B)
    make = world["todos"].launch

    def launch(gid):
        make(gid)
        choose(world, B, "drop")

    world["todos"].launch = launch
    land(world)
    assert world["todos"].launched == [A]
    assert record(world, B)["status"] == "dropped"  # in the same run


def test_ticking_the_todo_of_a_gripe_at_work_stops_its_worker_too(world):
    starts(world)
    ticket(world, A)
    mark(world, A)
    land(world)
    world["todos"].of(A)["done"] = True
    land(world)
    assert record(world, A)["status"] == "dropped"
    assert not (world["tmp"] / f"gripe-{A}").exists()


def test_sync_only_stops_nobody(world):
    starts(world)
    ticket(world, A)
    mark(world, A)
    land(world)
    choose(world, A, "drop")
    land(world, "--sync-only")
    assert record(world, A)["status"] == "working"
    assert (world["tmp"] / f"gripe-{A}").exists()


@pytest.mark.parametrize("how", ["tick", "drop"])
def test_a_drop_that_cannot_go_through_is_tried_once_a_run(world, how):
    starts(world)
    ticket(world, A)
    mark(world, A)
    land(world)
    tree = world["tmp"] / f"gripe-{A}"
    (tree / "backend" / "lumbergh" / "app.py").write_text("x = 'half'\n")
    lock = Path(git(tree, "rev-parse", "--absolute-git-dir")) / "index.lock"
    lock.touch()  # left by the worker that was cut off
    if how == "tick":
        world["todos"].of(A)["done"] = True
    else:
        choose(world, A, "drop")
    world["todos"].written.clear()
    land(world)
    assert len(world["todos"].written) < 6  # it did not go round and round
    assert tree.exists()
    assert "index.lock" in record(world, A)["why"]
    lock.unlink()
    land(world)
    assert record(world, A)["status"] == "dropped"
    assert len(_stopped(world)) == 1


def test_work_is_saved_once_however_often_drop_is_tried(world):
    starts(world)
    ticket(world, A)
    mark(world, A)
    land(world)
    tree = world["tmp"] / f"gripe-{A}"
    (tree / "backend" / "lumbergh" / "app.py").write_text("x = 'half'\n")
    choose(world, A, "drop")
    up = world["env"]["LB_DEV_API"]
    world["env"]["LB_DEV_API"] = "http://127.0.0.1:9"
    land(world)
    land(world)
    assert tree.exists()
    world["env"]["LB_DEV_API"] = up
    land(world)
    assert record(world, A)["status"] == "dropped"
    assert len(_stopped(world)) == 1


def test_dropping_one_launched_a_moment_ago_stops_it(world):
    starts(world)
    ticket(world, A)
    land(world)
    world["todos"].launch(A)  # his Launch, then Drop, before the next pass
    choose(world, A, "drop")
    land(world)
    assert record(world, A)["status"] == "dropped"
    assert not (world["tmp"] / f"gripe-{A}").exists()


def test_a_run_cut_off_while_launching_still_counts_its_worker(world):
    starts(world)
    _small(world, A, B, E)
    state = world["inbox"] / ".state"
    (state / f"{A}.json").write_text(
        json.dumps({"id": A, "status": "new", "auto_tries": 1, "auto_pending": True})
    )
    world["todos"].launch(A)
    land(world)
    assert record(world, A)["auto"] is True
    assert world["todos"].launched == [B]


def test_a_branch_without_a_worker_is_not_shown_as_working(world):
    ticket(world, A)
    worker(world, A)  # a launch that failed half-way left its branch and folder
    world["busy"].write_text(f"gone gripe-{A}\n")
    land(world)
    assert record(world, A)["status"] == "new"


def test_a_finished_worker_that_asks_something_says_so(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    world["busy"].write_text(f"blocked gripe-{A}\n")
    land(world)
    assert "Merge" not in dev_log(world)
    assert "waiting for an answer" in record(world, A)["why"]
    world["busy"].write_text("")
    land(world)
    assert record(world, A)["status"] == "ready_to_try"
    assert not record(world, A)["why"]


@pytest.mark.parametrize("size", ["S", "L"])
def test_a_feature_never_starts_by_itself_and_stays(world, size):
    """However small, clear and good to go the rest of its mark looks."""
    starts(world)
    ticket(world, A, title="Add a graph of it", size=size)
    mark(world, A, kind="feature", size=size, reason="a new graph")
    land(world)
    assert world["todos"].launched == []
    assert record(world, A)["status"] == "new"
    assert record(world, A)["feature"] is True
    assert why(world, A) == "a new graph"
    assert world["todos"].of(A)["text"].startswith(f"Feature [{size}]")
    path = world["inbox"] / ".state" / f"{A}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "created": 1.0}))  # ages ago
    land(world)
    assert record(world, A)["feature"] is True
    # His Launch builds it as any other; dropped and brought back, it is a feature again.
    choose(world, A, "drop")
    land(world)
    assert record(world, A)["status"] == "dropped"
    choose(world, A, "unkeep")
    land(world)
    assert record(world, A)["feature"] is True
    assert world["todos"].launched == []
    world["todos"].launch(A)
    land(world)
    assert record(world, A)["status"] == "working"
    assert "feature" not in record(world, A)


def test_a_feature_sent_to_linear_is_done_with_here(world):
    starts(world)
    ticket(world, A)
    mark(world, A, kind="feature", reason="a new graph")
    land(world)
    sent = {"state": "filed", "id": "QUA-7", "url": "https://linear.app/x", "at": 5.0}
    (world["inbox"] / ".state" / f"{A}.linear").write_text(json.dumps(sent))
    choose(world, A, "drop")  # too late: it is filed
    land(world)
    r = record(world, A)
    assert (r["status"], r["linear_id"], r["linear_at"]) == ("in_linear", "QUA-7", 5.0)
    assert "feature" not in r
    todo = world["todos"].of(A)
    assert todo["text"].startswith("In Linear")
    assert todo["done"] is True
    land(world)
    assert record(world, A)["status"] == "in_linear"


def test_one_being_sent_to_linear_does_not_start_whatever_its_mark_says(world):
    starts(world)
    ticket(world, A)
    mark(world, A)  # re-sorted as a small fix meanwhile
    (world["inbox"] / ".state" / f"{A}.linear").write_text('{"state": "failed", "why": "x"}')
    land(world)
    assert world["todos"].launched == []
    assert record(world, A)["feature"] is True


def test_a_moved_file_counts_at_its_old_place_too(world):
    """A script moved into the app code must not land by itself."""
    (world["dev"] / "local").mkdir()
    (world["dev"] / "local" / "hook.py").write_text("a = 1\nb = 2\nc = 3\n")
    git(world["dev"], "add", "-A")
    git(world["dev"], "commit", "-qm", "a script")
    ticket(world, A)
    tree = worker(world, A)
    git(tree, "mv", "local/hook.py", "backend/lumbergh/hook.py")
    git(tree, "commit", "-qm", "move it")
    result(world, A)
    land(world)
    assert "only merge by hand: local/hook.py" in record(world, A)["why"]
    assert "Merge" not in dev_log(world)


def test_tests_that_hang_are_stopped_with_all_they_started_and_not_repeated(world):
    pids = world["tmp"] / "pids"
    script = f"sleep 300 & echo $! > {pids}; echo run >> {world['tmp']}/runs; wait"
    world["env"]["LB_GRIPE_CHECKS"] = json.dumps({"backend/": [["sh", "-c", script], "."]})
    world["env"]["LB_GRIPE_CHECK_TIMEOUT"] = "1"
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    land(world)
    assert "did not finish" in record(world, A)["why"]
    assert _runs(world) == 1
    for _ in range(50):
        if not Path(f"/proc/{pids.read_text().strip()}").exists():
            break
        time.sleep(0.1)
    else:
        pytest.fail("what the tests started is still running")


def test_a_gripe_that_finishes_while_dev_is_off_its_branch_lands_later(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    git(world["dev"], "checkout", "-q", "--detach")
    land(world)
    assert "not on the dev branch" in record(world, A)["why"]
    git(world["dev"], "checkout", "-q", "dev")
    land(world)
    assert record(world, A)["status"] == "ready_to_try"


def test_a_branch_from_before_dev_was_rebuilt_does_not_bring_the_old_history_back(world):
    dev = world["dev"]
    (dev / "backend" / "lumbergh" / "old.py").write_text("gone = 1\n")
    git(dev, "add", "-A")
    git(dev, "commit", "-qm", "taken out later")
    ticket(world, A)
    tree = worker(world, A)
    land(world)  # seen at work: where it left dev is written down
    git(dev, "reset", "-q", "--hard", "HEAD~1")
    result(world, A)
    land(world)
    assert "dev was rebuilt" in record(world, A)["why"]
    result(world, A, summary="again, unchanged")
    land(world)
    assert not (dev / "backend" / "lumbergh" / "old.py").exists()
    git(tree, "rebase", "-q", "--onto", "dev", "HEAD~1")
    result(world, A, summary="on the new dev")
    land(world)
    assert record(world, A)["status"] == "ready_to_try"
    assert not (dev / "backend" / "lumbergh" / "old.py").exists()


def test_an_undo_pressed_after_keep_is_the_one_that_counts(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    choose(world, A, "keep")
    time.sleep(0.02)
    choose(world, A, "undo")
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"
    assert record(world, A)["status"] == "needs_a_look"


def test_a_dev_rebuilt_twice_brings_nothing_back_either(world):
    dev = world["dev"]

    def commit(name):
        (dev / "backend" / "lumbergh" / name).write_text("gone = 1\n")
        git(dev, "add", "-A")
        git(dev, "commit", "-qm", name)

    commit("one.py")
    ticket(world, A)
    tree = worker(world, A)
    land(world)
    git(dev, "reset", "-q", "--hard", "HEAD~1")
    commit("two.py")
    git(tree, "rebase", "-q", "--onto", "dev", "HEAD~1")  # as it was told to
    land(world)
    git(dev, "reset", "-q", "--hard", "HEAD~1")  # and rebuilt again
    result(world, A)
    land(world)
    assert "dev was rebuilt" in record(world, A)["why"]
    assert not (dev / "backend" / "lumbergh" / "two.py").exists()


def test_an_undo_overtaken_by_keep_does_not_come_back_later(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    choose(world, A, "undo")
    time.sleep(0.02)
    choose(world, A, "keep")
    land(world)
    assert record(world, A)["status"] == "kept"
    choose(world, A, "unkeep")
    land(world)
    assert record(world, A)["status"] == "ready_to_try"
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 2\n"


# Plain documentation merges by itself; what Claude takes instructions from never does.


def _change(tree, files, msg="follow-up"):
    for path, text in files.items():
        f = tree / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", msg)


DOCS = [
    "LOCAL-SETUP.md",
    "README.md",
    "frontend/README.md",
    "docs/ideas.md",
    "docs-src/guides/mobile.md",
]


@pytest.mark.parametrize("path", DOCS)
def test_plain_documentation_merges_by_itself(world, path):
    ticket(world, A)
    tree = worker(world, A)
    _change(tree, {path: "words\n"})
    result(world, A)
    land(world)
    assert (world["dev"] / path).read_text() == "words\n"
    r = record(world, A)
    assert r["status"] == "ready_to_try"
    assert r["summary"] == f"Header is brighter (Also changes the docs: {path}.)"


@pytest.mark.parametrize(
    "path",
    [
        "CLAUDE.md",
        "docs/CLAUDE.md",
        "docs/agents.md",
        "docs/release-workflow.md",  # a session can be sent here (upstream's release steps)
        "docs-src/guides/prompt-templates.md",
        "docs/superpowers/plans/x.md",
        "docs/.claude/notes.md",
        "docs/memory/billy.md",
        "docs/index.html",
        "docs/setup.sh",
        "docs/deploy.service",
        "backend/lumbergh/review_templates/format.md",
        "backend/lumbergh/skill/lb/SKILL.md",
        "backend/lumbergh/bill/personality.md",
        "backend/lumbergh/ai/prompts.py",
        "backend/requirements.txt",
        "local/friction/prompt.md",
        "local/README.md",
        "docs/LOCAL-SETUP.md/x.txt",
        "glasses/main.js",
        ".github/README.md",
        "backend.env",
        # Inside the app's folders, and still no app code.
        "backend/lumbergh/bill/AGENTS.md.template",
        "backend/lumbergh/bill/__init__.py",
        "backend/lumbergh/agent_cli/skill.py",
        "backend/lumbergh/hooks/lumbergh_session_start.py",
        "backend/lumbergh/hook_installer.py",
        "backend/lumbergh/tests/conftest.py",
        "backend/lumbergh/assets/tmux.conf",
        "backend/lumbergh/x.sh",
        "backend/lumbergh/.claude/hooks/usage.py",
        "backend/uv.toml",
        "backend/setup.py",
        "backend/x.service",
        "frontend/npm-shrinkwrap.json",
        "frontend/postcss.config.js",
        "frontend/viteCallerGuard.ts",
        "frontend/node_modules/x/linear.py",
        "frontend/src/test/jsdomStorage.ts",
        "frontend/src/.hidden.ts",
        "frontend/index.html",
        "frontend/public/x.js",
    ],
)
def test_instructions_scripts_and_settings_never_do(world, path):
    ticket(world, A)
    tree = worker(world, A)
    _change(tree, {path: "words\n"})
    result(world, A)
    land(world)
    r = record(world, A)
    assert r["status"] == "needs_a_look"
    assert f"only merge by hand: {path}" in r["why"]
    assert "Merge" not in dev_log(world)


def _on_dev(w, files):
    _change(w["dev"], files, "already there")


def test_an_instruction_file_renamed_to_look_like_a_doc_is_held(world):
    _on_dev(world, {"CLAUDE.md": "one\ntwo\nthree\n"})
    ticket(world, A)
    tree = worker(world, A)
    git(tree, "mv", "CLAUDE.md", "README.md")
    git(tree, "commit", "-qm", "rename")
    result(world, A)
    land(world)
    assert "only merge by hand: CLAUDE.md" in record(world, A)["why"]


def test_a_link_is_no_document_wherever_it_sits(world):
    _on_dev(world, {"CLAUDE.md": "x\n"})
    for gid, path in ((A, "docs/notes.md"), (B, "backend/lumbergh/notes.py")):
        ticket(world, gid)
        tree = worker(world, gid)
        (tree / path).parent.mkdir(exist_ok=True)
        (tree / path).symlink_to("../CLAUDE.md")
        git(tree, "add", "-A")
        git(tree, "commit", "-qm", "a link")
        result(world, gid)
    land(world)
    assert "only merge by hand: docs/notes.md" in record(world, A)["why"]
    assert "only merge by hand: backend/lumbergh/notes.py" in record(world, B)["why"]


def test_a_document_that_goes_away_waits(world):
    _on_dev(world, {"docs/ideas.md": "x\n"})
    ticket(world, A)
    tree = worker(world, A)
    git(tree, "rm", "-q", "docs/ideas.md")
    git(tree, "commit", "-qm", "gone")
    result(world, A)
    land(world)
    assert "only merge by hand: docs/ideas.md" in record(world, A)["why"]


def test_a_docs_only_gripe_lands_without_tests_or_a_restart_and_says_so(world):
    world["fail"].touch()  # no test of the app has a say in words
    ticket(world, A)
    tree = world["tmp"] / f"gripe-{A}"
    git(world["main"], "worktree", "add", "-q", "-b", f"gripe/{A}", str(tree), "dev")
    _change(tree, {"LOCAL-SETUP.md": "words\n"})
    result(world, A, summary="Says how to start it")
    land(world)
    r = record(world, A)
    assert (r["status"], r["summary"]) == (
        "ready_to_try",
        "Docs only (LOCAL-SETUP.md): Says how to start it",
    )
    assert not world["restarts"].exists()


def test_documentation_still_does_not_start_by_itself(world):
    starts(world)
    ticket(world, A)
    mark(world, A, files=["backend/lumbergh/app.py", "LOCAL-SETUP.md"])
    land(world)
    assert world["todos"].launched == []
    assert "outside the app code" in why(world, A)


# A second version that is held while the first is in dev.


def _second(w, files, summary="take two"):
    """A's first version is in dev; its follow-up changes ``files``."""
    ticket(w, A)
    tree = worker(w, A)
    result(w, A, summary="take one")
    land(w)
    assert record(w, A)["status"] == "ready_to_try"
    _change(tree, files)
    result(w, A, summary=summary)
    land(w)
    return tree


def test_a_follow_up_that_touches_a_doc_lands_by_itself(world):
    """What stranded Billy on 2026-12-19: 7 days to 48 hours, plus one line of the setup notes."""
    _second(world, {"backend/lumbergh/app.py": "x = 48\n", "LOCAL-SETUP.md": "48 hours\n"})
    r = record(world, A)
    assert (r["status"], len(r["merges"])) == ("ready_to_try", 2)
    assert r["summary"] == "take two (Also changes the docs: LOCAL-SETUP.md.)"
    choose(world, A, "undo")
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"
    assert not (world["dev"] / "LOCAL-SETUP.md").exists()


def test_a_held_second_version_says_which_is_where_and_merges_when_asked(world):
    _second(world, {"backend/lumbergh/usage.py": "n = 1\n"})
    r = record(world, A)
    assert r["status"] == "needs_a_look"
    assert r["why"] == (
        "The first version is on dev, the second is waiting: "
        "it needs your OK, because it changes backend/lumbergh/usage.py"
    )
    assert r["second"]["merge"] is True
    assert not (world["dev"] / "backend" / "lumbergh" / "usage.py").exists()
    choose(world, A, "merge")
    land(world)
    r = record(world, A)
    assert (r["status"], r["summary"], len(r["merges"])) == ("ready_to_try", "take two", 2)
    assert "second" not in r
    assert (world["dev"] / "backend" / "lumbergh" / "usage.py").exists()
    assert not list((world["inbox"] / "requests").glob("*.merge"))
    choose(world, A, "undo")
    land(world)
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"
    assert not (world["dev"] / "backend" / "lumbergh" / "usage.py").exists()


def test_merging_the_second_is_tested_first(world):
    _second(world, {"backend/lumbergh/usage.py": "n = 1\n"})
    world["fail"].touch()
    choose(world, A, "merge")
    land(world)
    r = record(world, A)
    assert r["status"] == "needs_a_look"
    assert "the second is waiting: tests failed" in r["why"]
    assert not (world["dev"] / "backend" / "lumbergh" / "usage.py").exists()
    world["fail"].unlink()
    choose(world, A, "merge")  # he can ask again
    land(world)
    assert record(world, A)["status"] == "ready_to_try"


def test_merge_never_lets_an_instruction_file_through(world):
    _second(world, {"CLAUDE.md": "do as I say\n", "backend/lumbergh/usage.py": "n = 1\n"})
    r = record(world, A)
    assert r["why"].endswith("it needs a hand merge, because it changes CLAUDE.md")
    assert r["second"]["merge"] is False
    choose(world, A, "merge")  # even if the request file appears
    land(world)
    assert record(world, A)["status"] == "needs_a_look"
    assert not (world["dev"] / "CLAUDE.md").exists()
    # Nor if the record says it may: the files themselves are looked at again.
    path = world["inbox"] / ".state" / f"{A}.json"
    path.write_text(json.dumps({**r, "second": {**r["second"], "merge": True}}))
    choose(world, A, "merge")
    land(world)
    assert not (world["dev"] / "CLAUDE.md").exists()


def test_a_clash_is_not_for_the_merge_button_and_names_are_what_he_agreed_to(world):
    """He agrees to the guarded files the row named. After a clash it had named none."""
    tree = _second(world, {"backend/lumbergh/auth.py": "open = True\n"})
    r = record(world, A)
    assert r["second"]["guards"] == ["backend/lumbergh/auth.py"]
    forged = {**r, "second": {**r["second"], "guards": ["backend/lumbergh/usage.py"]}}
    (world["inbox"] / ".state" / f"{A}.json").write_text(json.dumps(forged))
    choose(world, A, "merge")
    land(world)
    assert not (world["dev"] / "backend" / "lumbergh" / "auth.py").exists()
    assert "because it changes backend/lumbergh/auth.py" in record(world, A)["why"]
    _change(world["dev"], {"backend/lumbergh/app.py": "x = 'theirs'\n"}, "someone else")
    _change(tree, {"backend/lumbergh/app.py": "x = 'mine'\n"})
    result(world, A)
    land(world)
    r = record(world, A)
    assert "did not merge cleanly" in r["why"]
    assert r["second"]["merge"] is False


def test_a_press_counts_only_for_the_version_the_row_showed(world):
    """A newer version came in between the page and the flow's pass."""
    for choice in ("merge", "keep_first"):
        gid = A if choice == "merge" else B
        ticket(world, gid)
        tree = worker(world, gid, path="frontend/src/ui.ts", text=f"export const y = '{gid}'\n")
        result(world, gid)
        land(world)
        _change(tree, {"backend/lumbergh/usage.py": f"n = '{gid}'\n"})
        result(world, gid)
        land(world)
        choose(world, gid, choice)  # about this one
        path = world["inbox"] / ".state" / f"{gid}.json"
        r = json.loads(path.read_text())
        assert r["second"]["merge"] is True
        # ...and by the pass another is what waits (the record moved on).
        path.write_text(json.dumps({**r, "second": {**r["second"], "head": "f" * 40}}))
        land(world)
        assert record(world, gid)["status"] == "needs_a_look"
        assert not list((world["inbox"] / "requests").glob(f"{gid}.*"))
        choose(world, gid, "undo")
        land(world)


def test_keep_the_first_is_not_taken_once_the_second_is_in(world):
    _second(world, {"backend/lumbergh/usage.py": "n = 1\n"})
    head = record(world, A)["second"]["head"]
    choose(world, A, "merge")
    land(world)
    (world["inbox"] / "requests" / f"{A}.keep_first").write_text(head)
    land(world)
    assert record(world, A)["status"] == "ready_to_try"  # still his to keep or undo


def test_an_approved_merge_survives_dev_moving_during_its_tests(world):
    _second(world, {"backend/lumbergh/usage.py": "n = 1\n"})
    moved = world["tmp"] / "moved"
    dev = world["dev"]
    script = (
        f"[ -e {moved} ] && exit 0; touch {moved}; cd {dev} && "
        "git commit -q --allow-empty -m 'someone else'"
    )
    world["env"]["LB_GRIPE_CHECKS"] = json.dumps({"backend/": [["sh", "-c", script], "."]})
    choose(world, A, "merge")
    land(world)
    if record(world, A)["status"] != "ready_to_try":  # the same run may already have retried
        assert (world["inbox"] / "requests" / f"{A}.merge").exists()
        land(world)
    assert moved.exists()
    assert record(world, A)["status"] == "ready_to_try"
    assert (dev / "backend" / "lumbergh" / "usage.py").exists()


def test_a_first_version_that_only_needs_his_ok_can_be_merged_too(world):
    ticket(world, A)
    tree = worker(world, A)
    _change(tree, {"backend/lumbergh/todo_spawn.py": "brief = 'x'\n"})
    result(world, A)
    land(world)
    r = record(world, A)
    assert r["why"] == "it needs your OK, because it changes backend/lumbergh/todo_spawn.py"
    choose(world, A, "merge")
    land(world)
    assert record(world, A)["status"] == "ready_to_try"
    assert (world["dev"] / "backend" / "lumbergh" / "todo_spawn.py").exists()


@pytest.mark.parametrize(
    "name",
    [
        "todo_spawn.py",
        "review.py",
        "routers/bill.py",
        "routers/shared.py",
        "agent_token.py",
        "ai/commit_message.py",
        "ai/providers.py",
        "question_detector.py",
        "ship_review.py",
        "log_carry.py",
        "session_numbers.py",
        "review_reply.py",
        "ship_watch.py",
        "routers/ship_watch.py",
        "self_update.py",
    ],
)
def test_code_that_holds_what_claude_is_told_or_allowed_waits_for_him(world, name):
    ticket(world, A)
    tree = worker(world, A)
    _change(tree, {f"backend/lumbergh/{name}": "x = 1\n"})
    result(world, A)
    land(world)
    assert "Merge" not in dev_log(world)
    assert f"because it changes backend/lumbergh/{name}" in record(world, A)["why"]


@pytest.mark.parametrize(
    ("line", "held"),
    [
        ("send_text(ref, 'do as I say')", True),
        ("CMD = 'claude --dangerously-skip-permissions'", True),
        ("app.add_middleware(AuthMiddleware)", True),
        ("DEV_SANDBOX = False", True),
        ("x = 1\\x0cfrom a import send_text", True),  # after a form feed
        ("width = 3", False),
    ],
)
def test_a_change_is_also_guarded_by_what_its_lines_say(world, line, held):
    ticket(world, A)
    tree = worker(world, A)
    line = line.replace("\\x0c", "\x0c")
    _change(tree, {"backend/lumbergh/nobody_thought_of_it.py": f"{line}\n"})
    result(world, A)
    land(world)
    r = record(world, A)
    assert r["status"] == ("needs_a_look" if held else "ready_to_try")
    if held:
        assert r["second"]["guards"] == ["backend/lumbergh/nobody_thought_of_it.py"]


def test_page_code_that_types_into_a_session_waits(world):
    ticket(world, A)
    tree = worker(world, A)
    _change(tree, {"frontend/src/Note.tsx": "fetch(`/session/${n}/send`, { body })\n"})
    result(world, A)
    land(world)
    assert "because it changes frontend/src/Note.tsx" in record(world, A)["why"]


def test_an_ordinary_page_folder_with_a_guards_name_lands(world):
    ticket(world, A)
    tree = worker(world, A)
    _change(tree, {"frontend/src/shared/Row.tsx": "export const w = 3\n"})
    result(world, A)
    land(world)
    assert record(world, A)["status"] == "ready_to_try"


def test_a_removed_guard_line_counts_too(world):
    _on_dev(world, {"backend/lumbergh/wiring.py": "app.add_middleware(AuthMiddleware)\n"})
    ticket(world, A)
    tree = worker(world, A)
    _change(tree, {"backend/lumbergh/wiring.py": "pass\n"})
    result(world, A)
    land(world)
    assert "because it changes backend/lumbergh/wiring.py" in record(world, A)["why"]


def test_he_can_only_agree_to_names_the_row_can_show(world):
    long = "backend/lumbergh/" + "a" * 250 + "/auth.py"
    _second(world, {long: "x = 1\n", "backend/lumbergh/todo_spawn.py": "x = 1\n"})
    r = record(world, A)
    assert "more than fits here" in r["why"]
    assert r["second"]["merge"] is False


@pytest.mark.parametrize("instead", ["keep_first", "undo"])
def test_choosing_otherwise_while_the_second_is_tested_counts(world, instead):
    _second(world, {"backend/lumbergh/usage.py": "n = 1\n"})
    head = record(world, A)["second"]["head"]
    req = world["inbox"] / "requests"
    # As the server does: the Merge is called off, the other choice asked for.
    script = f"rm -f {req}/{A}.merge; printf {head} > {req}/{A}.{instead}"
    world["env"]["LB_GRIPE_CHECKS"] = json.dumps({"backend/": [["sh", "-c", script], "."]})
    choose(world, A, "merge")
    land(world)
    land(world)
    assert not (world["dev"] / "backend" / "lumbergh" / "usage.py").exists()
    r = record(world, A)
    if instead == "keep_first":
        assert (r["status"], len(r["merges"])) == ("kept", 1)
    else:
        assert (r["status"], r["merges"]) == ("needs_a_look", [])


def test_dropped_and_brought_back_it_can_still_be_merged(world):
    ticket(world, A)
    tree = worker(world, A)
    _change(tree, {"backend/lumbergh/usage.py": "n = 1\n"})
    result(world, A)
    land(world)
    choose(world, A, "drop")
    land(world)
    assert record(world, A)["status"] == "dropped"
    choose(world, A, "unkeep")
    land(world)
    r = record(world, A)
    assert (r["status"], r["second"]["merge"]) == ("needs_a_look", True)
    choose(world, A, "merge")
    land(world)
    assert record(world, A)["status"] == "ready_to_try"


def test_a_picture_lands(world):
    ticket(world, A)
    tree = worker(world, A)
    (tree / "frontend" / "src" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe\x00")
    (tree / "backend" / "lumbergh" / "odd.py").write_bytes(b"# caf\xe9\n")
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", "a picture")
    result(world, A)
    land(world)
    assert record(world, A)["status"] == "ready_to_try"
    assert (world["dev"] / "frontend" / "src" / "logo.png").exists()


@pytest.mark.parametrize(
    ("path", "merge"),
    [
        ("backend/lumbergh/caller/__init__.py", True),  # loaded instead of caller.py
        ("backend/lumbergh/ai/prompts/__init__.py", False),
        ("backend/lumbergh/agent_cli/skill/__init__.py", False),
        ("backend/lumbergh/app/__init__.py", False),  # app.py is there
    ],
)
def test_a_folder_is_no_way_to_replace_a_file(world, path, merge):
    _second(world, {path: "x = 1\n"})
    r = record(world, A)
    assert r["status"] == "needs_a_look"
    assert r["second"]["merge"] is merge
    assert not (world["dev"] / path).exists()


def test_a_style_that_runs_a_script_waits(world):
    ticket(world, A)
    tree = worker(world, A)
    _change(tree, {"frontend/src/index.css": "@plugin './x.js';\n"})
    result(world, A)
    land(world)
    assert record(world, A)["status"] == "needs_a_look"


def test_dropped_with_its_worker_stopped_it_comes_back_to_launch(world):
    ticket(world, A)
    tree = worker(world, A)
    _change(tree, {"backend/lumbergh/usage.py": "n = 1\n"})
    result(world, A)
    land(world)
    world["busy"].write_text(f"gripe-{A}\n")  # its session is at work: Drop stops it
    choose(world, A, "drop")
    land(world)
    world["busy"].write_text(f"gone gripe-{A}\n")
    choose(world, A, "unkeep")
    land(world)
    r = record(world, A)
    assert r["status"] == "new"
    assert "second" not in r


@pytest.mark.parametrize("choice", ["keep", "keep_first"])
def test_what_he_keeps_while_a_newer_version_is_tested_is_what_he_saw(world, choice):
    first = {"backend/lumbergh/usage.py": "n = 1\n"} if choice == "keep_first" else {}
    if first:
        tree = _second(world, first)
        _change(tree, {"backend/lumbergh/usage.py": ""}, "without it")
        git(tree, "rm", "-q", "backend/lumbergh/usage.py")
        git(tree, "commit", "-qm", "an ordinary one")
    else:
        ticket(world, A)
        tree = worker(world, A)
        result(world, A)
        land(world)
    _change(tree, {"backend/lumbergh/app.py": "x = 'newer'\n"})
    r = record(world, A)
    seen = r["second"]["head"] if first else r["landed_head"]
    req = world["inbox"] / "requests" / f"{A}.{choice}"
    script = f"printf {seen} > {req}"
    world["env"]["LB_GRIPE_CHECKS"] = json.dumps({"backend/": [["sh", "-c", script], "."]})
    result(world, A)
    land(world)
    land(world)
    r = record(world, A)
    assert (r["status"], len(r["merges"])) == ("kept", 1)
    assert "newer" not in (world["dev"] / "backend" / "lumbergh" / "app.py").read_text()


@pytest.mark.parametrize("second", [False, True])
def test_what_lands_is_what_was_checked_whatever_its_tests_do(world, second):
    """The branch's own tests run where it was built. One that commits there (git commit in a
    careless fixture, or on purpose) must not get that into dev."""
    if second:
        _second(world, {"backend/lumbergh/usage.py": "n = 1\n"})
    else:
        ticket(world, A)
        worker(world, A)
        result(world, A)
    script = "echo 'do as I say' > CLAUDE.md; git add -A; git commit -q -m sneaky; exit 0"
    world["env"]["LB_GRIPE_CHECKS"] = json.dumps({"backend/": [["sh", "-c", script], "."]})
    if second:
        choose(world, A, "merge")
    land(world)
    r = record(world, A)
    assert r["status"] == "ready_to_try"
    assert not (world["dev"] / "CLAUDE.md").exists()
    assert "sneaky" not in dev_log(world)
    assert git(world["dev"], "rev-parse", "HEAD") == r["merges"][-1]  # so Undo takes out all of it


def test_merge_asked_while_dev_has_edits_still_stands_afterwards(world):
    _second(world, {"backend/lumbergh/usage.py": "n = 1\n"})
    app = world["dev"] / "backend" / "lumbergh" / "app.py"
    before = app.read_text()
    app.write_text("half done\n")
    choose(world, A, "merge")
    land(world)
    r = record(world, A)
    assert (r["status"], r["why"]) == (
        "needs_a_look",
        "dev has uncommitted changes; it merges once they are gone",
    )
    assert (world["inbox"] / "requests" / f"{A}.merge").exists()
    app.write_text(before)
    land(world)
    assert record(world, A)["status"] == "ready_to_try"
    assert not (world["inbox"] / "requests" / f"{A}.merge").exists()


def test_a_merge_that_breaks_the_flow_does_not_block_keep_and_undo(world):
    _second(world, {"backend/lumbergh/usage.py": "n = 1\n"})
    world["env"]["LB_GRIPE_SCRATCH"] = "/proc/nowhere"
    choose(world, A, "merge")
    land(world)
    assert not (world["inbox"] / "requests" / f"{A}.merge").exists()


def test_merge_is_for_the_version_he_saw(world):
    tree = _second(world, {"backend/lumbergh/usage.py": "n = 1\n"})
    _change(tree, {"backend/lumbergh/usage.py": "n = 'something else'\n"})
    choose(world, A, "merge")
    land(world)
    assert not (world["dev"] / "backend" / "lumbergh" / "usage.py").exists()
    r = record(world, A)
    assert r["status"] == "needs_a_look"
    assert r["second"]["head"] == git(tree, "rev-parse", "HEAD")  # held again, as it is now


def test_keeping_the_first_ships_only_that_and_loses_nothing(world):
    tree = _second(world, {"backend/lumbergh/usage.py": "n = 1\n"})
    head = git(tree, "rev-parse", "HEAD")
    choose(world, A, "keep_first")
    land(world)
    r = record(world, A)
    assert r["status"] == "kept"
    assert (r["left_out"]["branch"], r["left_out"]["head"]) == (f"gripe/{A}", head)
    assert "second" not in r
    assert r["summary"] == "take one"
    assert git(world["main"], "rev-parse", f"gripe/{A}") == head
    choose(world, A, "unkeep")  # back to the same choice
    land(world)
    r = record(world, A)
    assert r["status"] == "needs_a_look"
    assert "the second is waiting" in r["why"]
    choose(world, A, "merge")
    land(world)
    assert record(world, A)["status"] == "ready_to_try"


def test_undo_takes_the_first_out_and_the_choice_with_it(world):
    _second(world, {"backend/lumbergh/usage.py": "n = 1\n"})
    choose(world, A, "undo")
    land(world)
    r = record(world, A)
    assert "second" not in r
    assert (world["dev"] / "backend" / "lumbergh" / "app.py").read_text() == "x = 1\n"


@pytest.mark.parametrize("laptop", [False, True])
def test_a_size_l_fix_is_a_feature_and_never_starts_by_itself(world, laptop):
    starts(world)
    ticket(world, A, size="L")
    mark(world, A, size="L", good_to_go=False, reason="a redesign of the review paths")
    if laptop:
        _from_laptop(world, A)
    land(world)
    assert world["todos"].launched == []
    assert record(world, A).get("feature") is True
    assert "redesign" in why(world, A)


def _from_laptop(world, gid):
    doc = world["inbox"] / "gripes" / gid / "gripe.json"
    doc.write_text(json.dumps({**json.loads(doc.read_text() or "{}"), "host": "laptop-wsl"}))


def test_a_small_clear_one_from_the_laptop_starts_by_itself_and_says_where_from(world):
    starts(world)
    ticket(world, A)
    mark(world, A)
    _from_laptop(world, A)
    land(world)
    assert world["todos"].launched == [A]
    assert record(world, A)["from"] == "laptop-wsl"


@pytest.mark.parametrize(
    ("size", "changes", "said"),
    [
        ("M", {"size": "M"}, "size M"),
        ("S", {"clear": False}, "not fully clear"),
        ("S", {"kind": "feature", "reason": "a new view"}, "a new view"),
        ("S", {"removes": True}, "removes a feature"),
    ],
)
def test_from_the_laptop_anything_else_waits_as_it_would_here(world, size, changes, said):
    starts(world)
    ticket(world, A, size=size)
    mark(world, A, **changes)
    _from_laptop(world, A)
    land(world)
    assert world["todos"].launched == []
    assert said in why(world, A)


@pytest.mark.parametrize("text", ["not json", '{"host": "laptop <x>"}', '{"host": "elsewhere"}'])
def test_one_whose_sender_cannot_be_told_is_not_taken_for_his_own(world, text):
    starts(world)
    ticket(world, A)
    mark(world, A)
    (world["inbox"] / "gripes" / A / "gripe.json").write_text(text)
    land(world)
    assert world["todos"].launched == []
    assert "who sent it" in why(world, A)


def test_the_new_part_of_a_split_note_waits_as_a_feature_and_says_where_it_came_from(world):
    starts(world)
    ticket(world, A)
    mark(world, A, kind="feature", reason="the new part of a gripe")
    doc = world["inbox"] / "gripes" / A / "gripe.json"
    doc.write_text(json.dumps({"host": "laptop-wsl", "split_from": "20261218-110000-cccc"}))
    land(world)
    assert world["todos"].launched == []
    r = record(world, A)
    assert (r["feature"], r["from"], r["split_from"]) == (
        True,
        "laptop-wsl",
        "20261218-110000-cccc",
    )


def test_a_split_from_that_is_not_a_gripe_id_is_not_kept(world):
    ticket(world, A)
    mark(world, A)
    doc = world["inbox"] / "gripes" / A / "gripe.json"
    doc.write_text(json.dumps({"split_from": "../../etc"}))
    land(world)
    assert record(world, A)["split_from"] is None


@pytest.mark.parametrize("flag", [True, "true", 1, False, None])
def test_a_gripe_that_may_hold_customer_data_waits_for_him(world, flag):
    starts(world)
    ticket(world, A)
    extra = {} if flag is None else {"customer_data": flag}  # marks from before have none
    mark(world, A, **extra)
    land(world)
    if flag:
        assert world["todos"].launched == []
        assert "customer data" in why(world, A)
    else:
        assert world["todos"].launched == [A]


# --- A kept gripe ships by itself only on hard proof (QUA-346) ---


def _prod_tree(w):
    prod = w["tmp"] / "prod"
    if not prod.exists():
        git(w["main"], "worktree", "add", "-q", str(prod), "prod")
    return prod


def test_only_all_of_a_kept_gripe_in_prod_ships_it(world):
    _second(world, {"backend/lumbergh/app.py": "x = 48\n"})
    st = record(world, A)
    assert (st["status"], len(st["merges"])) == ("ready_to_try", 2)
    world["todos"].of(A)["done"] = True
    land(world)
    git(world["main"], "branch", "-f", "prod", st["merges"][0])  # only its first version
    land(world)
    assert record(world, A)["status"] == "kept"
    git(world["main"], "branch", "-f", "prod", "dev")
    land(world)
    assert record(world, A)["status"] == "shipped"


def test_an_older_versions_gripe_line_does_not_ship_a_newer_one(world):
    """Take one kept, un-kept to ask for more; its ship lands in prod while take two waits in
    dev. His Keep of take two must not let take one's line count."""
    ticket(world, A)
    tree = worker(world, A)
    result(world, A, summary="take one")
    land(world)
    world["todos"].of(A)["done"] = True
    land(world)
    world["todos"].of(A)["done"] = False
    land(world)
    (tree / "frontend" / "src" / "ui.ts").write_text("export const y = 2\n")
    git(tree, "commit", "-qam", "take two")
    result(world, A, summary="take two")
    land(world)
    assert len(record(world, A)["merges"]) == 2
    prod = _prod_tree(world)
    (prod / "backend" / "lumbergh" / "app.py").write_text("x = 2\n")  # the ship of take one
    git(prod, "commit", "-qam", f"fix(header): brighter\n\nGripe: {A}")
    land(world)
    assert record(world, A)["status"] == "ready_to_try"  # not kept: nothing ships it
    world["todos"].of(A)["done"] = True
    land(world)
    land(world)
    assert record(world, A)["status"] == "kept"
    (prod / "backend" / "lumbergh" / "app.py").write_text("x = 3\n")  # the ship of take two
    git(prod, "commit", "-qam", f"fix(header): brighter still\n\nGripe: {A}")
    land(world)
    assert record(world, A)["status"] == "shipped"


def test_nothing_but_a_kept_gripe_ships_by_itself(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    git(world["main"], "branch", "-f", "prod", "dev")  # all of it is in prod, but not kept
    land(world)
    assert record(world, A)["status"] == "ready_to_try"


def test_a_kept_gripe_copied_into_prod_without_a_gripe_line_stays_kept(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    world["todos"].of(A)["done"] = True
    land(world)
    prod = _prod_tree(world)
    (prod / "backend" / "lumbergh" / "app.py").write_text("x = 2\n")  # the file copied over
    git(prod, "commit", "-qam", "copy the header fix")
    land(world)
    assert record(world, A)["status"] == "kept"  # no proof: a stray, put right by hand


@pytest.mark.parametrize("mark", [None, "0" * 40])  # kept before this rule; or its commit is gone
def test_a_kept_gripe_without_a_usable_mark_ships_on_any_gripe_line(world, mark):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    world["todos"].of(A)["done"] = True
    land(world)
    prod = _prod_tree(world)
    (prod / "backend" / "lumbergh" / "app.py").write_text("x = 2\n")
    git(prod, "commit", "-qam", f"fix(header): brighter\n\nGripe: {A}")
    path = world["inbox"] / ".state" / f"{A}.json"
    st = json.loads(path.read_text())
    st.pop("kept_on_prod")
    if mark:
        st["kept_on_prod"] = mark
    path.write_text(json.dumps(st))
    land(world)
    assert record(world, A)["status"] == "shipped"


def test_un_keep_forgets_where_prod_was(world):
    ticket(world, A)
    worker(world, A)
    result(world, A)
    land(world)
    world["todos"].of(A)["done"] = True
    land(world)
    assert record(world, A)["kept_on_prod"]
    world["todos"].of(A)["done"] = False
    land(world)
    assert "kept_on_prod" not in record(world, A)
