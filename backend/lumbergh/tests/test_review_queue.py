"""The pull-request queue: the first pass and the second opinion for several PRs, two at a
time, each in its own copy and its own session.

GitHub is the local bare repo of test_review_prs; tmux and Claude are faked here.
"""

import json
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi import HTTPException
from tinydb import Query

from lumbergh import review, review_prs, review_queue
from lumbergh.idle_detector import SessionState
from lumbergh.routers import review as review_router
from lumbergh.routers import sessions
from lumbergh.tests.test_review_prs import (  # noqa: F401 - fixtures
    HEAD,
    _clean,
    _clock,
    _commit,
    _git,
    client,
    gh,
    github,
    repo,
)

PRS = (7, 9, 10, 12)
REAL_DELIVER = review_queue._deliver
REAL_STARTED_HERE = review_queue._started_here


class Fake:
    """Stands in for Claude and tmux: reviews wait for `go`, sessions are names in a set."""

    def __init__(self):
        self.go = threading.Event()
        self.go.set()
        self.now = self.most = 0
        self.copies: list[str] = []
        self.error: dict[str, str] = {}
        self.live: set[str] = set()
        self.states: dict[str, SessionState] = {}
        self.typed: list[tuple[str, str]] = []
        self.launched: list[tuple[str, str, str]] = []
        self.undelivered: str | None = None
        self.others: set[str] = set()  # live, but started by somebody else
        self.pressed: list[str] = []
        self.lock = threading.Lock()

    def reviewer(self, _reviewer, workdir, _prompt):
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
            self.copies.append(workdir)
        self.go.wait(10)
        with self.lock:
            self.now -= 1
        for part, why in self.error.items():
            if part in workdir:
                raise review.ReviewError(why)
        return "## Verdict\n**ship**\n\n## Findings\n1. nit - a.py:1 - x", 0.1, ["x"]

    def open(self, name, workdir, launch_command=""):
        self.live.add(name)
        self.launched.append((name, str(workdir), launch_command))

    def close(self, name, cleanup_worktree=False):  # noqa: ARG002
        self.live.discard(name)
        sessions.sessions_table.remove(Query().name == name)

    def deliver(self, _item, name, line):
        if self.undelivered:
            return self.undelivered
        self.typed.append((name, line))
        return None

    def answer(self, name):
        line = next(t for n, t in self.typed if n == name)
        rid = line.split("Answer to review ")[1].split('"')[0].strip(" .")
        assert review.capture_response(
            name,
            f"Approve. Fine.\nAnswer to review {rid}\nR1: confirmed - yes\nS1: nit - a.py:1 - y",
        )


@pytest.fixture
def q(monkeypatch, github, gh, client, tmp_path):  # noqa: F811, ARG001
    hub, head = github
    seed = tmp_path / "seed"
    for n in PRS[1:]:
        _git(seed, "checkout", "-q", "-B", f"b{n}", "origin/main")
        _commit(seed, f"f{n}.py", f"n = {n}\n", f"change {n}")
        _git(seed, "push", "-q", str(hub), f"HEAD:refs/pull/{n}/head")
    HEAD[0] = head
    f = Fake()
    monkeypatch.setattr(review, "run_reviewer", f.reviewer)
    monkeypatch.setattr(review_prs, "head_now", lambda *_a: None)
    monkeypatch.setattr(review_queue, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(review_queue, "IDLE_SETTLE", 0.1)
    monkeypatch.setattr(review_queue, "ASKING_SETTLE", 0.1)
    monkeypatch.setattr(review_queue, "_short_of_memory", lambda: None)
    monkeypatch.setattr(review_queue, "_deliver", f.deliver)
    monkeypatch.setattr(review_queue, "_alive", lambda n: n in f.live)
    monkeypatch.setattr(review_queue, "_started_here", lambda n, _desk: n not in f.others)
    monkeypatch.setattr(review_queue, "_interrupt", f.pressed.append)
    monkeypatch.setattr(review_queue, "STOP_SECONDS", 0.05)
    monkeypatch.setattr(review_queue, "_state", lambda n: f.states.get(n, SessionState.WORKING))
    monkeypatch.setattr(sessions, "create_tmux_session", f.open)
    monkeypatch.setattr(sessions, "delete_session", f.close)
    monkeypatch.setattr(sessions, "get_live_sessions", lambda: {n: {} for n in f.live})
    review_queue.reset()
    sessions.sessions_table.truncate()
    yield f
    f.go.set()
    review_queue._items.clear()  # every thread sees its row gone and stops
    _until(lambda: not review_queue.running())
    review_queue.reset()
    sessions.sessions_table.truncate()


def _until(ok, what="it"):
    for _ in range(500):
        if ok():
            return
        time.sleep(0.02)
    raise AssertionError(f"{what} never happened: {review_queue._items}")


def _rows(client):  # noqa: F811
    r = client.get("/api/sessions/s/prs/queue")
    assert r.status_code == 200, r.text
    return {i["number"]: i for i in r.json()["items"]}


def _add(client, *numbers, **extra):  # noqa: F811
    return client.post(
        "/api/sessions/s/prs/queue",
        json={"prs": [{"number": n, "title": f"PR {n}", **extra} for n in numbers]},
    ).json()


def _at(client, number, state):  # noqa: F811
    _until(lambda: _rows(client)[number]["state"] == state, f"#{number} {state}")
    return _rows(client)[number]


def test_both_steps_run_ahead_and_the_answer_waits_in_the_prs_own_session(q, client, repo):  # noqa: F811
    before = _git(repo, "status", "--porcelain=v1", "--branch")
    refs = _git(repo, "for-each-ref")
    _add(client, 7)
    _until(lambda: q.typed)
    assert client.get("/api/review/busy").json()["busy"] is True  # don't restart over it
    row = _rows(client)[7]
    assert row["state"] == "opinion"
    name = row["session"]
    assert name == "proj-pr7"
    # The same hand-back line the Send button types, into the PR's session only.
    item = review_queue._items[0]
    job = review.get(item.key)
    assert q.typed == [(name, review.handback_prompt(job.path, pr=7, folder=job.folder))]
    # A brand-new conversation, in a folder that is neither the checkout nor the PR's copy.
    _, desk, launch = q.launched[0]
    assert launch.split()[0] == "claude"
    assert "--continue" not in launch
    assert desk not in (str(repo), job.folder)
    assert _git(desk, "rev-parse", "HEAD") == _git(repo, "rev-parse", "HEAD")
    assert (Path(desk) / "a.py").read_text() == "x = 1\n"  # not the PR's code
    assert _git(desk, "branch", "--show-current") == ""  # on no branch
    assert str(desk) in _git(repo, "worktree", "list")  # which is why Claude trusts it
    # It nests under the repo's session.
    meta = sessions.get_stored_sessions()[name]
    assert (meta["type"], meta["worktree_parent_repo"]) == ("pr_review", str(repo))
    listed = [
        {"name": "s", "workdir": str(repo), "type": "direct"},
        {"name": name, "workdir": desk, "type": "pr_review", "worktreeParentRepo": str(repo)},
    ]
    sessions._annotate_hierarchy(listed)
    assert (listed[1]["role"], listed[1]["parent"]) == ("worker", "s")

    q.answer(name)
    assert _at(client, 7, "ready")["note"] is None
    assert review.get(item.key).missed[0]["id"] == "S1"  # the log of misses is still kept
    log = (review.CONFIG_DIR / "reviews" / "log.jsonl").read_text()
    assert '"event": "answered"' in log
    assert '"missed"' in log
    # The user's checkout is as it was, down to its refs.
    assert _git(repo, "status", "--porcelain=v1", "--branch") == before
    assert _git(repo, "for-each-ref") == refs


def test_two_at_a_time_and_the_rest_wait_their_turn(q, client):  # noqa: F811
    q.go.clear()
    _add(client, 7, 9, 10, 12)
    _until(lambda: q.now == 2)
    states = [r["state"] for r in _rows(client).values()]
    assert states == ["first_pass", "first_pass", "queued", "queued"]
    q.go.set()
    for n in (7, 9):  # the second step holds the place too
        _at(client, n, "opinion")
    assert _rows(client)[10]["state"] == "queued"
    _until(lambda: len(q.typed) == 2)
    q.answer("proj-pr7")
    _at(client, 10, "opinion")
    assert _rows(client)[12]["state"] == "queued"
    assert q.most == 2


def test_two_prs_of_one_repo_never_share_a_copy_a_review_file_or_a_session(q, client):  # noqa: F811
    _add(client, 9, 10)
    _until(lambda: len(q.typed) == 2)
    a, b = review_queue._items
    ja, jb = review.get(a.key), review.get(b.key)
    assert (Path(ja.folder) / "f9.py").exists()
    assert not (Path(ja.folder) / "f10.py").exists()
    assert (Path(jb.folder) / "f10.py").exists()
    assert not (Path(jb.folder) / "f9.py").exists()
    for x, y in ((ja.path, jb.path), (ja.folder, jb.folder), (a.desk, b.desk), (a.key, b.key)):
        assert x != y
    q.answer("proj-pr9")
    _at(client, 9, "ready")
    assert _rows(client)[10]["state"] == "opinion"  # one answer is not taken for the other's
    assert Path(jb.folder).is_dir()


def test_review_changes_works_as_before_while_the_queue_is_busy(q, client):  # noqa: F811
    q.go.clear()
    _add(client, 7, 9)
    _until(lambda: q.now == 2)
    assert review.busy() is False  # the queue's two first passes do not count
    r = client.post("/api/sessions/s/review", json={})
    assert r.status_code == 200, r.text
    q.go.set()
    _until(lambda: not review.busy())
    _until(lambda: len(q.typed) == 2)
    assert client.get("/api/sessions/s/review").json()["job"]["state"] == "ready"


def test_a_copy_held_by_a_row_outlives_the_daily_clean_up(q, client):  # noqa: F811
    import os

    _add(client, 7)
    _until(lambda: q.typed)
    folder = review_queue._items[0].folder
    os.utime(folder, (1, 1))
    review_prs.prune("someone")
    assert Path(folder).is_dir()


def test_a_first_pass_that_fails_says_why_and_lets_the_next_one_start(q, client):  # noqa: F811
    q.error["-pr7-"] = "usage limit reached"
    _add(client, 7, 9, 10)
    row = _at(client, 7, "failed")
    assert row["note"] == "first pass: usage limit reached"
    _at(client, 10, "opinion")
    q.error.clear()
    assert client.post("/api/sessions/s/prs/queue/7/retry").status_code == 200
    _until(lambda: len(q.typed) == 2)
    q.answer("proj-pr9")
    _at(client, 7, "opinion")


def test_a_pr_that_cannot_be_fetched_fails_with_the_reason(q, client):  # noqa: F811, ARG001
    _add(client, 999)
    assert "no open pull request #999" in _at(client, 999, "failed")["note"]


def test_a_second_step_that_cannot_start_fails_and_a_retry_keeps_the_first_pass(q, client):  # noqa: F811
    q.undelivered = "the agent never became ready"
    _add(client, 7)
    row = _at(client, 7, "failed")
    assert row["note"] == "second opinion: the agent never became ready"
    assert row["session"] == "proj-pr7"  # kept open, to look at
    first_desk = review_queue._items[0].desk
    q.undelivered = None
    _until(lambda: not review_queue.running())
    client.post("/api/sessions/s/prs/queue/7/retry")
    _until(lambda: q.typed)
    assert len(q.copies) == 1  # the first pass was not paid for twice
    assert q.live == {"proj-pr7"}  # the old session was closed, not left beside the new one
    assert Path(review_queue._items[0].desk).is_dir()
    assert first_desk


def test_a_retry_after_new_commits_starts_over(q, client, monkeypatch):  # noqa: F811
    q.undelivered = "no"
    _add(client, 7)
    _at(client, 7, "failed")
    _until(lambda: not review_queue.running())
    monkeypatch.setattr(review_prs, "head_now", lambda *_a: "f" * 40)
    client.post("/api/sessions/s/prs/queue/7/retry")
    _until(lambda: len(q.copies) == 2)


def test_a_session_that_closes_before_answering_fails_its_row(q, client):  # noqa: F811
    _add(client, 7)
    _until(lambda: q.typed)
    q.live.clear()
    assert "closed before it answered" in _at(client, 7, "failed")["note"]


def test_a_session_stopped_on_a_question_asks_for_you_and_frees_its_place(q, client):  # noqa: F811
    _add(client, 7, 9, 10)
    _until(lambda: len(q.typed) == 2)
    q.states["proj-pr7"] = SessionState.BLOCKED
    assert "stopped on a question" in _at(client, 7, "asking")["note"]
    _at(client, 10, "opinion")
    q.answer("proj-pr7")  # answered after all
    row = _rows(client)[7]
    assert (row["state"], row["note"]) == ("ready", None)


def test_an_answer_nobody_recorded_is_still_ready(q, client):  # noqa: F811
    _add(client, 7)
    _until(lambda: q.typed)
    q.states["proj-pr7"] = SessionState.IDLE
    assert "not recorded" in _at(client, 7, "ready")["note"]


def test_done_closes_the_session_and_its_folders_and_keeps_the_review(q, client, repo):  # noqa: F811
    sessions.sessions_table.insert({"name": "s", "workdir": str(repo), "type": "direct"})
    q.live.add("s")
    _add(client, 7)
    _until(lambda: q.typed)
    q.answer("proj-pr7")
    _at(client, 7, "ready")
    item = review_queue._items[0]
    desk, path = item.desk, review.get(item.key).path
    # From the review's own session too: its PRs tab shows the same queue.
    assert review_queue.rows(desk)[0]["number"] == 7
    assert client.post("/api/sessions/s/prs/queue/7/done").json()["items"] == []
    assert q.live == {"s"}
    assert "s" in sessions.get_stored_sessions()
    assert not Path(desk).exists()
    assert str(desk) not in _git(repo, "worktree", "list")
    assert not Path(item.folder).exists()
    assert Path(path).is_file()
    assert repo.is_dir()


def test_done_never_closes_a_session_the_row_did_not_open(q, client, repo):  # noqa: F811
    _add(client, 7)
    _until(lambda: q.typed)
    sessions.sessions_table.update(
        {"type": "direct", "workdir": str(repo)}, Query().name == "proj-pr7"
    )
    client.post("/api/sessions/s/prs/queue/7/done")
    assert q.live == {"proj-pr7"}


def test_a_name_already_in_use_is_left_alone(q, client):  # noqa: F811
    q.live.add("proj-pr7")
    _add(client, 7)
    _until(lambda: q.typed)
    assert q.typed[0][0] == "proj-pr7-2"


def test_cancel_while_waiting_and_not_during_the_first_pass(q, client):  # noqa: F811
    q.go.clear()
    _add(client, 7, 9, 10)
    _until(lambda: q.now == 2)
    assert client.post("/api/sessions/s/prs/queue/7/done").status_code == 409
    assert client.post("/api/sessions/s/prs/queue/10/done").status_code == 200
    assert set(_rows(client)) == {7, 9}


def test_the_queue_has_a_limit_and_names_what_did_not_fit(q, client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(review_queue, "MAX_OPEN", 3)
    q.go.clear()
    d = _add(client, 7, 9, 10, 12)
    assert "#12" in d["problem"]
    assert len(d["items"]) == 3
    assert _add(client, 7)["problem"] is None  # already there: nothing to say


def test_low_memory_holds_the_queue_and_says_so(q, client, monkeypatch):  # noqa: F811
    why = "waiting for memory: 400 MB free, needs 1000"
    monkeypatch.setattr(review_queue, "_short_of_memory", lambda: why)
    _add(client, 7)
    row = _rows(client)[7]
    assert (row["state"], row["note"]) == ("queued", why)
    assert review_queue._timer.interval == review_queue.HELD_RETRY_SECONDS
    monkeypatch.setattr(review_queue, "_short_of_memory", lambda: None)
    review_queue._tick()
    _until(lambda: q.typed)
    assert _rows(client)[7]["note"] is None


def _restart(q, monkeypatch):
    """What a new Lumbergh process finds: the saved queue, jobs, sessions and folders, and no
    threads. A killed server tidies nothing up, so neither do its threads here."""
    saved = review_queue._file().read_text()
    with monkeypatch.context() as m:
        m.setattr(review_queue, "_clean", lambda _i: None)
        review_queue._items.clear()
        q.go.set()
        _until(lambda: not review_queue.running())
    review_queue.reset()
    review.reset()
    review_queue._file().write_text(saved)


def test_a_restart_fails_what_was_cut_off_and_carries_on_with_the_rest(q, client, monkeypatch):  # noqa: F811
    _add(client, 7)
    _until(lambda: review_queue._items[0].delivered)
    q.go.clear()
    _add(client, 9, 10)
    _until(lambda: q.now == 1)
    _until(lambda: review_queue._items[1].folder)
    _restart(q, monkeypatch)
    review.mark(review_queue_key(7), "sent")
    review_queue.resume()
    rows = _rows(client)
    assert rows[7]["state"] == "opinion"  # its session is still at work: keep waiting
    assert (rows[9]["state"], rows[9]["note"]) == (
        "failed",
        "Lumbergh restarted during the first pass",
    )
    _at(client, 10, "opinion")  # was waiting, went on
    q.answer("proj-pr7")
    _at(client, 7, "ready")
    client.post("/api/sessions/s/prs/queue/9/retry")
    _until(lambda: len(q.typed) == 3)
    assert _rows(client)[9]["state"] == "opinion"


def review_queue_key(number):
    review_queue._load()
    return next(i.key for i in review_queue._items if i.number == number)


def test_a_restart_that_took_the_sessions_too_leaves_rows_to_retry(q, client, monkeypatch):  # noqa: F811
    _add(client, 7)
    _until(lambda: review_queue._items[0].delivered)
    _restart(q, monkeypatch)
    q.live.clear()  # WSL was shut down: tmux went with it
    review_queue.resume()
    assert _rows(client)[7]["state"] == "failed"
    q.typed.clear()
    client.post("/api/sessions/s/prs/queue/7/retry")
    _until(lambda: q.typed)
    assert len(q.copies) == 1


def test_old_rows_close_themselves_but_not_one_still_in_use(q, client, monkeypatch):  # noqa: F811
    from lumbergh import last_reply

    q.error["-pr10-"] = "nope"
    _add(client, 7, 9)
    _until(lambda: len(q.typed) == 2)
    for n in (7, 9):
        q.answer(f"proj-pr{n}")
        _at(client, n, "ready")
    _add(client, 10)
    _at(client, 10, "failed")
    _until(lambda: not review_queue.running())
    for i in review_queue._items:
        i.changed_at = time.time() - 4 * 24 * 3600
    now = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
    monkeypatch.setattr(last_reply, "last_activity", lambda n: now if n == "proj-pr9" else None)
    review_queue._tick()
    assert set(_rows(client)) == {9}
    assert q.live == {"proj-pr9"}


def test_an_empty_queue_sets_no_timer(q, client):  # noqa: F811, ARG001
    review_queue.resume()
    assert review_queue._timer is None
    assert _rows(client) == {}


def test_cancelled_while_its_session_starts_types_into_no_other(q, client, monkeypatch):  # noqa: F811
    """tmux takes a name that is gone for one that begins like it: proj-pr7 for proj-pr7-fix."""
    from lumbergh import tmux_pty

    monkeypatch.setattr(review_queue, "_deliver", REAL_DELIVER)
    targets, keys = [], []

    def capture(target):
        targets.append(target)
        if len(targets) == 3:
            q.live.add("proj-pr7-fix")
            client.post("/api/sessions/s/prs/queue/7/done")
        return "still booting"

    monkeypatch.setattr(tmux_pty, "capture_pane_text", capture)
    monkeypatch.setattr(tmux_pty, "send_text", lambda *a: keys.append(a) or True)
    monkeypatch.setattr(tmux_pty, "send_key", lambda *a: keys.append(a) or True)
    _add(client, 7)
    _until(lambda: len(targets) >= 3 and not review_queue.running())
    assert set(targets) == {"=proj-pr7:"}  # exactly that session, never one named like it
    assert len(targets) == 3  # and no look after the cancel
    assert keys == []
    _until(lambda: q.live == {"proj-pr7-fix"})
    assert _rows(client) == {}


def test_cancelled_while_its_folder_is_made_leaves_nothing(q, client, repo, monkeypatch):  # noqa: F811
    real = review_queue._make_desk
    made = []

    def slow(where, desk):
        client.post("/api/sessions/s/prs/queue/7/done")
        real(where, desk)
        made.append(desk)

    monkeypatch.setattr(review_queue, "_make_desk", slow)
    _add(client, 7)
    _until(lambda: made and sessions.get_stored_sessions() == {} and not made[0].exists())
    assert len(_git(repo, "worktree", "list").splitlines()) == 1
    assert q.live == set()


def test_what_writes_to_github_waits_for_a_yes_in_its_terminal(q, client):  # noqa: F811

    _add(client, 7)
    _until(lambda: q.typed)
    cmd, flag, settings = shlex.split(q.launched[0][2])
    assert (cmd, flag) == ("claude", "--settings")
    told = json.loads(Path(settings).read_text())
    ask = told["permissions"]["ask"]
    assert {"Bash(git push:*)", "Bash(gh pr comment:*)", "Bash(gh pr review:*)"} <= set(ask)
    [guard] = told["hooks"]["PreToolUse"]
    assert guard["matcher"] == "*"
    assert told["disableAllHooks"] is False
    command = guard["hooks"][0]["command"]
    call = {"tool_name": "Bash", "tool_input": {"command": "git -C /x push origin main"}}

    def run(cmd):
        return subprocess.run(
            ["sh", "-c", cmd], input=json.dumps(call), capture_output=True, text=True, check=False
        )

    out = json.loads(run(command).stdout)
    assert out["hookSpecificOutput"]["permissionDecision"] == "ask"
    # Its Python is gone (an update, a moved folder): nothing gets through, not everything.
    assert run(command.replace("pr_opinion_guard.py", "gone.py")).returncode == 2


def test_the_prs_session_cannot_be_forked_out_of_its_guard(q, client):  # noqa: F811
    _add(client, 7)
    _until(lambda: q.typed)
    body = sessions.CreateSessionRequest(name="f", workdir="/x", fork_from="proj-pr7")
    with pytest.raises(HTTPException, match="can't be forked"):
        sessions._fork_launch_command(body)


def test_starting_its_claude_again_keeps_the_guard(q):  # noqa: ARG001
    again = sessions._relaunch_command({"type": "pr_review"})
    first, second = again.split(" || ")
    assert first.startswith("claude --settings ")
    assert first.endswith(" --continue")
    assert second.startswith("claude --settings ")
    assert "--settings" not in sessions._relaunch_command({"type": "direct"})


def test_a_session_tmux_lost_comes_back_with_the_guard(q, tmp_path):
    sessions.recreate_tmux_session("pr", tmp_path, {"type": "pr_review"})
    sessions.recreate_tmux_session("his", tmp_path, {"type": "direct"})
    assert [(n, launch.count("--settings")) for n, _, launch in q.launched] == [
        ("pr", 2),
        ("his", 0),
    ]


def test_another_agent_is_refused_before_anything_is_paid_for(q, client, repo):  # noqa: F811
    review_queue.add(str(repo), [{"number": 7}], provider="codex")
    assert "Claude Code only" in _at(client, 7, "failed")["note"]
    assert not q.copies


def test_a_second_opinion_out_of_time_is_stopped_and_kept(q, client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(review_queue, "ANSWER_TIMEOUT", 0.2)

    def stop(name):
        q.pressed.append(name)
        q.states[name] = SessionState.IDLE

    monkeypatch.setattr(review_queue, "_interrupt", stop)
    _add(client, 7)
    row = _at(client, 7, "failed")
    assert "ran out of time" in row["note"]
    assert row["session"] == "proj-pr7"  # to open
    assert q.pressed == ["proj-pr7"]
    assert q.live == {"proj-pr7"}
    # Retry: the session starts over, the first pass is not paid for again.
    monkeypatch.setattr(review_queue, "ANSWER_TIMEOUT", 60)
    q.states.clear()
    _until(lambda: not review_queue.running())
    client.post("/api/sessions/s/prs/queue/7/retry")
    _until(lambda: len(q.typed) == 2)
    assert len(q.copies) == 1


def test_one_that_will_not_stop_loses_its_claude_not_its_session(q, client, monkeypatch):  # noqa: F811
    ended = []
    monkeypatch.setattr(review_queue, "ANSWER_TIMEOUT", 0.2)
    monkeypatch.setattr(review_queue, "_end_claude", lambda _i, name: ended.append(name))
    _add(client, 7)
    assert "ran out of time" in _at(client, 7, "failed")["note"]
    assert q.pressed == ["proj-pr7"] * review_queue.STOP_TRIES
    assert ended == ["proj-pr7"]
    assert q.live == {"proj-pr7"}


def test_out_of_time_presses_once_even_if_it_looks_idle_and_never_elsewhere(q):
    item = review_queue.Item(id="x", repo="/r", number=7, desk="/d")
    review_queue._items.append(item)
    q.states["proj-pr7"] = SessionState.IDLE
    with pytest.raises(review.ReviewError, match="ran out of time"):
        review_queue._out_of_time(item, "proj-pr7")
    assert q.pressed == ["proj-pr7"]
    q.others.add("his")
    with pytest.raises(review.ReviewError, match="session closed"):
        review_queue._out_of_time(item, "his")
    assert q.pressed == ["proj-pr7"]


def test_retry_does_not_throw_away_an_answer_given_meanwhile(q, client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(review_queue, "ANSWER_TIMEOUT", 0.2)
    _add(client, 7)
    _at(client, 7, "failed")
    _until(lambda: not review_queue.running())
    q.answer("proj-pr7")
    r = client.post("/api/sessions/s/prs/queue/7/retry")
    assert r.status_code >= 400
    assert _rows(client)[7]["state"] == "ready"
    assert q.live == {"proj-pr7"}
    assert len(q.copies) == 1


def test_only_the_rows_own_claude_is_ended(q, monkeypatch):
    killed = []
    monkeypatch.setattr(sessions, "_get_pane_pid", lambda name: f"pid of {name}")
    monkeypatch.setattr(sessions, "_kill_pane_children", killed.append)
    item = review_queue.Item(id="x", repo="/r", number=7, desk="/d")
    q.others.add("his")
    review_queue._end_claude(item, "his")
    assert killed == []
    review_queue._end_claude(item, "proj-pr7")
    assert killed == ["pid of =proj-pr7:"]


def test_one_carried_on_by_hand_still_becomes_ready(q, client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(review_queue, "ANSWER_TIMEOUT", 0.2)
    _add(client, 7)
    _at(client, 7, "failed")
    q.answer("proj-pr7")
    assert _rows(client)[7]["state"] == "ready"


def test_done_leaves_a_session_that_took_the_name_since(q, client):  # noqa: F811
    """tmux restarted, say, and another Lumbergh's queue gave the free name to its own."""
    _add(client, 7)
    _until(lambda: q.typed)
    q.others.add("proj-pr7")
    client.post("/api/sessions/s/prs/queue/7/done")
    _until(lambda: "proj-pr7" not in sessions.get_stored_sessions())
    assert q.live == {"proj-pr7"}


def test_whose_session_it_is_goes_by_the_folder_it_was_started_in(monkeypatch, tmp_path):
    said = {"=mine:": f"{tmp_path}\n", "=other:": "/elsewhere\n"}

    def tmux(cmd, **_kw):
        where = said.get(cmd[cmd.index("-t") + 1], "")
        return subprocess.CompletedProcess(cmd, 0 if where else 1, where, "")

    monkeypatch.setattr(review_queue.subprocess, "run", tmux)
    assert REAL_STARTED_HERE("mine", str(tmp_path))
    assert not REAL_STARTED_HERE("other", str(tmp_path))
    assert not REAL_STARTED_HERE("gone", str(tmp_path))


def test_a_restart_clears_sessions_whose_row_is_gone_but_only_its_own(q, client):  # noqa: F811
    _add(client, 7)
    _until(lambda: q.typed)
    desk = Path(q.launched[0][1])
    prods = {"name": "proj-pr8", "type": "pr_review", "workdir": "/prod/reviews/.desks/proj-pr8-x"}
    sessions.sessions_table.insert(prods)
    q.live.add("proj-pr8")
    review_queue._running.add("held")  # stands in for a Lumbergh that stopped right here
    with review_queue._lock:
        item = review_queue._items.pop()
        review_queue._clean, real = (lambda _i: None), review_queue._clean
    try:
        _until(lambda: item.id not in review_queue._running)
    finally:
        review_queue._clean = real
        review_queue._running.discard("held")
    assert desk.is_dir()
    assert "proj-pr7" in q.live
    review_queue.resume()
    assert q.live == {"proj-pr8"}
    assert not desk.exists()


def test_a_folder_git_still_believes_in_does_not_stop_a_retry(q, repo):  # noqa: ARG001, F811
    desk = review_queue._desks() / "proj-pr7-x"
    review_queue._make_desk(str(repo), desk)
    _git(repo, "worktree", "lock", str(desk))
    shutil.rmtree(desk)
    review_queue._make_desk(str(repo), desk)
    assert desk.is_dir()


def test_two_repos_of_one_name_get_two_sessions(q, client, repo, tmp_path, github):  # noqa: F811
    twin = tmp_path / "elsewhere" / "proj"
    twin.parent.mkdir()
    _git(tmp_path, "clone", "-q", str(github[0]), str(twin))
    _add(client, 7)
    review_queue.add(str(twin), [{"number": 7}])
    _until(lambda: len(q.typed) == 2)
    assert sorted(n for n, _ in q.typed) == ["proj-pr7", "proj-pr7-2"]
    assert repo != twin


def test_done_from_the_prs_own_session_still_shows_the_rest(q, client, repo, monkeypatch):  # noqa: F811
    _add(client, 7, 9)
    _until(lambda: len(q.typed) == 2)
    q.answer("proj-pr7")
    _at(client, 7, "ready")
    monkeypatch.setattr(
        review_router, "get_session_workdir", lambda _n: Path(review_queue._items[0].desk)
    )
    r = client.post("/api/sessions/proj-pr7/prs/queue/7/done").json()
    assert [i["number"] for i in r["items"]] == [9]
    assert repo


def test_fetching_a_pr_adds_no_ref_and_no_tag(q, client, repo, tmp_path, github):  # noqa: F811
    seed = tmp_path / "seed"
    _git(seed, "tag", "v9", "refs/heads/teammate")
    _git(seed, "push", "-q", str(github[0]), "v9")
    before = _git(repo, "for-each-ref")
    _add(client, 7)
    _until(lambda: q.typed)
    assert _git(repo, "for-each-ref") == before


def test_every_worktree_of_a_repo_shows_the_same_queue(q, client, repo, tmp_path):  # noqa: F811
    # Before, the queue was kept per folder: a PR queued from the repo's own session showed
    # as an ordinary row, with a tick box, in a worktree's PRs tab, and could be queued twice.
    side = tmp_path / "side-worktree"
    _git(repo, "worktree", "add", "-q", "--detach", str(side))
    q.go.clear()
    _add(client, 7)
    _until(lambda: q.now == 1)
    there = review_queue.rows(str(side))
    assert [(r["number"], r["state"]) for r in there] == [(7, "first_pass")]
    assert review_queue.add(str(side), [{"number": 7, "title": "PR 7"}]) is None
    assert len(review_queue._items) == 1  # not queued a second time from the worktree
    q.go.set()
