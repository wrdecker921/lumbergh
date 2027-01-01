"""The merge watcher (QUA-328): what it ships, what it refuses, and that it never loops.
And the review receipt it relies on (ship_review). lb-ship itself is run for real in
test_lb_ship.py."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from lumbergh import ship_review
from lumbergh import ship_watch as sw


@pytest.fixture
def here(monkeypatch, tmp_path):
    monkeypatch.setattr(sw, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(sw, "DEV_SANDBOX", False)
    key = tmp_path / "ship-signing"
    key.touch()
    monkeypatch.setattr(sw, "SHIP_KEY", key)
    monkeypatch.setattr(sw.shutil, "which", lambda _c: "/usr/bin/gh")
    monkeypatch.setenv("LUMBERGH_SHIP_REVIEWS", str(tmp_path / "reviews"))
    return tmp_path


PROD, TIP, PRHEAD = "a" * 40, "c" * 40, "b" * 40


def _world(  # noqa: C901 - one fake GitHub and git for every case
monkeypatch, *, merged_by="me", ff=True, parent=PROD, commits=1, packages="",
           pr=True, first_parent=1):  # fmt: skip
    def fake_git(*args):  # noqa: C901
        if args[:2] == ("merge-base", "--is-ancestor"):
            if args[2] == PROD and args[3] == TIP and not ff:
                raise subprocess.CalledProcessError(1, "git")
            if args[2] == TIP:
                raise subprocess.CalledProcessError(1, "git")  # prod is not ahead
            return ""
        if args[0] == "remote":
            return "git@github.com:me/lumbergh.git"
        if args[0] == "rev-list":
            return "\n".join(["x"] * first_parent)
        if args[0] == "rev-parse":
            if args[1] == "HEAD":
                return PROD
            if args[1] in (f"{TIP}^1", f"{TIP}~{commits}"):
                return parent
            if args[1] == "FETCH_HEAD":
                return TIP
            if args[1].endswith("^{tree}"):
                return "d" * 40
        if args[0] == "diff":
            return packages
        if args[0] == "log":
            return "c1 feat: x"
        if args[0] == "fetch":
            return ""
        raise AssertionError(args)

    def fake_gh(path):
        if path == "user":
            return {"login": "me"}
        if path.endswith("/pulls") and "commits" in path:
            return [{"number": 9, "merge_commit_sha": TIP, "merged_at": "x",
                     "base": {"ref": "my-local-changes"}}] if pr else []  # fmt: skip
        if path.endswith("/pulls/9"):
            return {"number": 9, "merged_by": {"login": merged_by}, "commits": commits,
                    "title": "a change"}  # fmt: skip
        raise AssertionError(path)

    monkeypatch.setattr(sw, "_git", fake_git)
    monkeypatch.setattr(sw, "_gh_json", fake_gh)
    monkeypatch.setattr(ship_review, "tree_of", lambda _ref: "d" * 40)


def test_off_by_default_and_never_without_the_ship_key(here, monkeypatch):
    assert sw.enabled()[0] is False
    sw.switch_file().touch()
    assert sw.enabled()[0] is True
    monkeypatch.setattr(sw, "SHIP_KEY", here / "none")
    assert sw.enabled()[0] is False


@pytest.mark.usefixtures("here")
def test_a_merge_of_yours_onto_prod_is_ready(monkeypatch):
    _world(monkeypatch)
    assert sw.check(PROD, TIP) == {"state": "ready", "pr": 9, "title": "a change"}


@pytest.mark.parametrize(
    ("world", "words"),
    [
        ({"merged_by": "someone"}, "merged by someone, not you"),
        ({"pr": False}, "not the merge of a PR"),
        ({"ff": False}, "not a fast-forward"),
        ({"parent": "e" * 40}, "holds more than PR #9's merge"),
        ({"first_parent": 3, "commits": 2}, "holds more than PR #9's merge"),
    ],
)
@pytest.mark.usefixtures("here")
def test_anything_else_is_refused(monkeypatch, world, words):
    _world(monkeypatch, **world)
    d = sw.check(PROD, TIP)
    assert d["state"] == "refused"
    assert words in d["reason"]


@pytest.mark.usefixtures("here")
def test_a_rebase_merge_of_the_prs_commits_counts(monkeypatch):
    _world(monkeypatch, first_parent=3, commits=3)
    assert sw.check(PROD, TIP)["state"] == "ready"


@pytest.mark.usefixtures("here")
def test_a_package_change_is_held_for_billy(monkeypatch):
    _world(monkeypatch, packages="frontend/package.json")
    assert sw.check(PROD, TIP)["state"] == "held"


def _no_ship(monkeypatch):
    started = []
    monkeypatch.setattr(sw, "_start_ship", lambda tip, pr: started.append((tip, pr)))
    return started


@pytest.mark.usefixtures("here")
def test_a_passing_receipt_starts_the_ship(monkeypatch):
    _world(monkeypatch)
    started = _no_ship(monkeypatch)
    ship_review.write_receipt("d" * 40, "SHIP", "fine", PROD)
    asyncio.run(sw.run_once())
    assert started == [(TIP, 9)]
    assert sw.read_state()["state"] == "shipping"


@pytest.mark.usefixtures("here")
def test_no_receipt_runs_the_review_once_and_a_hold_ships_nothing(monkeypatch):
    _world(monkeypatch)
    started = _no_ship(monkeypatch)
    reviews = []

    def fake_review(base, target):
        reviews.append((base, target))
        ship_review.write_receipt("d" * 40, "HOLD", "MUST FIX: x", PROD)
        return "HOLD", "MUST FIX: x", 0.4

    monkeypatch.setattr(ship_review, "review", fake_review)
    asyncio.run(sw.run_once())
    asyncio.run(sw.run_once())  # the same tip again: no second review, no ship
    assert reviews == [(PROD, TIP)]
    assert started == []
    assert sw.read_state()["state"] == "held"


@pytest.mark.usefixtures("here")
def test_a_refused_tip_is_not_looked_at_again_until_billy_says_so(monkeypatch):
    _world(monkeypatch, merged_by="someone")
    calls = []
    real = sw.check
    monkeypatch.setattr(sw, "check", lambda p, t: calls.append(t) or real(p, t))
    asyncio.run(sw.run_once())
    asyncio.run(sw.run_once())
    assert len(calls) == 1
    sw.forget()
    asyncio.run(sw.run_once())
    assert len(calls) == 2


@pytest.mark.usefixtures("here")
def test_prod_at_the_tip_does_nothing(monkeypatch):
    _world(monkeypatch)
    monkeypatch.setattr(sw, "_fork_tip", lambda: PROD)
    started = _no_ship(monkeypatch)
    asyncio.run(sw.run_once())
    assert started == []
    assert sw.read_state() == {}


def test_settle_reads_the_ship_log(here):
    sw.write_state({"state": "shipping", "tip": TIP, "pr": 9})
    (here / "ship-log.jsonl").write_text(
        '{"state": "shipped", "to": "'
        + TIP
        + '", "tag": "ship/x", "rollback": "rb", "detail": "ok"}\n'
    )
    sw.settle()
    s = sw.read_state()
    assert s["state"] == "shipped"
    assert s["tag"] == "ship/x"
    assert s["seen"] is False


# -- ship_review ---------------------------------------------------------------------------------


def test_the_verdict_must_be_a_plain_ship():
    assert ship_review.verdict_of("all good\n\n**SHIP**") == "SHIP"
    assert ship_review.verdict_of("MUST FIX x\nDO NOT SHIP") == "HOLD"
    assert ship_review.verdict_of("SHIP, once tests pass") == "HOLD"
    assert ship_review.verdict_of("") == "HOLD"


@pytest.mark.usefixtures("here")
def test_receipts_are_keyed_by_tree_and_only_ship_or_hold_count():
    t = "f" * 40
    assert ship_review.receipt(t) is None
    ship_review.write_receipt(t, "SHIP", "ok", PROD)
    assert ship_review.receipt(t) == "SHIP"
    assert ship_review.receipt("../../etc/passwd") is None


@pytest.mark.usefixtures("here")
def test_a_review_that_cannot_run_is_a_hold(monkeypatch, tmp_path):
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for i in (1, 2):
        (repo / "f").write_text(str(i))
        subprocess.run(["git", "-C", str(repo), "add", "f"], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit",
             "-q", "-m", str(i)],
            check=True,
        )  # fmt: skip
    monkeypatch.setattr(ship_review, "REPO", repo)

    def broken(_prompt, _work, _model):
        raise RuntimeError("no reviewer")

    monkeypatch.setattr(ship_review, "_run_reviewer", broken)
    verdict, text, _ = ship_review.review("HEAD~1", "HEAD")
    assert verdict == "HOLD"
    assert "could not run" in text
    tree = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD^{tree}"], capture_output=True, text=True
    ).stdout.strip()
    assert ship_review.receipt(tree) == "HOLD"


def test_a_ship_that_stopped_early_is_seen_without_a_restart(here):
    now = sw.time.time()
    sw.write_state({"state": "shipping", "tip": TIP, "pr": 9, "started": now})
    (here / "ship-log.jsonl").write_text(
        f'{{"at": {now + 5}, "state": "stopped", "door": "fork", "pr": 9, '
        '"detail": "not restarting: busy"}\n'
    )
    sw.settle()
    s = sw.read_state()
    assert s["state"] == "failed"
    assert s["reason"] == "not restarting: busy"


@pytest.mark.usefixtures("here")
def test_a_review_that_never_finished_is_not_run_again(monkeypatch):
    _world(monkeypatch)
    started = _no_ship(monkeypatch)
    sw.write_state({"state": "reviewing", "tip": TIP, "pr": 9})
    reviews = []
    monkeypatch.setattr(ship_review, "review", lambda _b, t: reviews.append(t) or ("SHIP", "", 0))
    asyncio.run(sw.run_once())
    assert reviews == []
    assert started == []
    assert sw.read_state()["state"] == "held"


@pytest.mark.usefixtures("here")
def test_a_receipt_from_another_base_does_not_count(monkeypatch):
    _world(monkeypatch)
    started = _no_ship(monkeypatch)
    ship_review.write_receipt("d" * 40, "SHIP", "fine", "e" * 40)
    monkeypatch.setattr(ship_review, "review", lambda _b, _t: ("HOLD", "no", 0))
    asyncio.run(sw.run_once())
    assert started == []


@pytest.mark.usefixtures("here")
def test_github_not_answering_is_tried_a_few_times_then_waits(monkeypatch):
    _world(monkeypatch)

    def down(_path):
        raise subprocess.CalledProcessError(1, "gh")

    monkeypatch.setattr(sw, "_gh_json", down)
    for _ in range(sw.MAX_TRIES + 2):
        asyncio.run(sw.run_once())
    assert sw.read_state()["state"] == "failed"


@pytest.mark.usefixtures("here")
def test_receipts_record_the_base():
    t = "f" * 40
    ship_review.write_receipt(t, "SHIP", "ok", PROD)
    assert ship_review.receipt(t, PROD) == "SHIP"
    assert ship_review.receipt(t, "e" * 40) is None


def test_another_ships_stop_is_not_taken_as_ours(here):
    now = sw.time.time()
    sw.write_state({"state": "shipping", "tip": TIP, "pr": 9, "started": now})
    (here / "ship-log.jsonl").write_text(
        f'{{"at": {now + 5}, "state": "stopped", "door": "branch", "pr": null, "detail": "another ship is running"}}\n'
    )
    sw.settle()
    assert sw.read_state()["state"] == "shipping"


@pytest.mark.usefixtures("here")
def test_a_ship_that_never_reports_back_is_counted_as_failed(monkeypatch):
    sw.write_state({"state": "shipping", "tip": TIP, "pr": 9, "started": 100})
    monkeypatch.setattr(sw.time, "time", lambda: 100 + sw.SHIP_GIVES_UP + 1)
    sw.settle()
    assert sw.read_state()["state"] == "failed"


@pytest.mark.usefixtures("here")
def test_look_again_after_a_hold_lets_the_review_run_again(monkeypatch):
    _world(monkeypatch)
    ship_review.write_receipt("d" * 40, "HOLD", "could not run", PROD)
    sw.write_state({"state": "held", "tip": TIP, "pr": 9})
    sw.forget()
    assert ship_review.receipt("d" * 40) is None
    assert sw.read_state() == {}


@pytest.mark.usefixtures("here")
def test_without_the_switch_it_only_tells(monkeypatch):
    _world(monkeypatch)
    started = _no_ship(monkeypatch)
    reviews = []
    monkeypatch.setattr(ship_review, "review", lambda _b, t: reviews.append(t) or ("SHIP", "", 0))
    assert sw.mode()[0] == "notify"
    asyncio.run(sw.run_once("notify"))
    s = sw.read_state()
    assert s["state"] == "waiting"
    assert s["pr"] == 9
    assert s["subjects"] == ["c1 feat: x"]
    assert reviews == []
    assert started == []
    sw.mark_seen()
    asyncio.run(sw.run_once("notify"))  # told once: the OK stays
    assert sw.read_state()["seen"] is True


@pytest.mark.usefixtures("here")
def test_turning_the_switch_on_finishes_a_waiting_pr(monkeypatch):
    _world(monkeypatch)
    started = _no_ship(monkeypatch)
    ship_review.write_receipt("d" * 40, "SHIP", "fine", PROD)
    asyncio.run(sw.run_once("notify"))
    assert started == []
    asyncio.run(sw.run_once("ship"))
    assert started == [(TIP, 9)]


def test_no_ship_key_means_silent(here, monkeypatch):
    monkeypatch.setattr(sw, "SHIP_KEY", here / "none")
    assert sw.mode()[0] == "off"
    assert sw.status()["enabled"] is False


@pytest.mark.usefixtures("here")
def test_the_check_runs_from_the_command_line(monkeypatch, capsys):
    _world(monkeypatch)
    assert sw.main(["--check", PROD, TIP]) == 0
    assert '"pr": 9' in capsys.readouterr().out
    _world(monkeypatch, merged_by="someone")
    assert sw.main(["--check", PROD, TIP]) == 1


@pytest.mark.usefixtures("here")
def test_a_waiting_pr_is_done_once_the_chat_ships_it(monkeypatch):
    _world(monkeypatch)
    asyncio.run(sw.run_once("notify"))
    assert sw.read_state()["state"] == "waiting"
    # "ship" in the chat lands it: prod is now the tip, and the ship log says so.
    (sw.CONFIG_DIR / "ship-log.jsonl").write_text(
        '{"at": 1, "state": "shipped", "to": "' + TIP + '", "tag": "ship/x"}\n'
    )
    real = sw._git

    def shipped_git(*args):
        if args[:2] == ("merge-base", "--is-ancestor") and args[2] == TIP and args[3] == TIP:
            return ""
        if args[:2] == ("rev-parse", "HEAD"):
            return TIP
        return real(*args)

    monkeypatch.setattr(sw, "_git", shipped_git)
    asyncio.run(sw.run_once("notify"))
    s = sw.read_state()
    assert s["state"] == "shipped"
    assert s["tag"] == "ship/x"
    assert s["seen"] is True


@pytest.mark.usefixtures("here")
def test_a_waiting_pr_stays_waiting_until_the_ship_log_says_shipped(monkeypatch):
    _world(monkeypatch)
    asyncio.run(sw.run_once("notify"))
    sw.write_state({**sw.read_state(), "seen": True})
    asyncio.run(sw.run_once("notify"))
    assert sw.read_state()["state"] == "waiting"


STOPPED_REVIEW = """
import sys, time
from pathlib import Path
from lumbergh import ship_review
repo, started = Path(sys.argv[1]), Path(sys.argv[2])
ship_review.REPO = repo
def slow(_prompt, workdir, _model):
    started.write_text(str(workdir))
    time.sleep(60)
ship_review._run_reviewer = slow
sys.exit(ship_review.main(["HEAD", "--base", "HEAD~1"]))
"""


def _default_signals():
    for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(s, signal.SIG_DFL)


@pytest.mark.parametrize("sig", ["TERM", "HUP", "INT"])
def test_a_stopped_review_removes_its_copy_and_writes_no_receipt(tmp_path, sig):
    repo = tmp_path / "repo"
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-C", str(repo)]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for n in (1, 2):
        (repo / "f.txt").write_text(f"{n}\n")
        subprocess.run([*git, "add", "f.txt"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", str(n)], check=True)
    started = tmp_path / "started"
    data = tmp_path / "data"
    env = {
        **os.environ,
        "LUMBERGH_SHIP_REVIEWS": str(tmp_path / "reviews"),
        "LUMBERGH_DATA_DIR": str(data),
    }
    p = subprocess.Popen(
        [sys.executable, "-c", STOPPED_REVIEW, str(repo), str(started)],
        env=env, cwd=os.path.dirname(os.path.dirname(ship_review.__file__)),
        preexec_fn=_default_signals,  # a background job starts with SIGINT ignored
    )  # fmt: skip
    for _ in range(200):
        if started.exists():
            break
        time.sleep(0.05)
    work = Path(started.read_text())
    assert work.exists()
    p.send_signal(getattr(signal, f"SIG{sig}"))
    assert p.wait(timeout=20) == 128 + getattr(signal, f"SIG{sig}")
    assert not work.exists()
    assert not work.parent.exists()  # the throwaway folder too
    listed = subprocess.run([*git, "worktree", "list"], capture_output=True, text=True).stdout
    assert str(work) not in listed
    assert not (tmp_path / "reviews").exists() or not any((tmp_path / "reviews").iterdir())
    (told,) = (data / "reviews" / "runs").glob("*.json")  # the work feed hears of it
    end = json.loads(told.read_text())["end"]
    assert (end["state"], end["verdict"], end["cost_usd"]) == ("interrupted", None, None)


def test_a_review_under_nohup_survives_a_hangup(tmp_path):
    repo = tmp_path / "repo"
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-C", str(repo)]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for n in (1, 2):
        (repo / "f.txt").write_text(f"{n}\n")
        subprocess.run([*git, "add", "f.txt"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", str(n)], check=True)
    started = tmp_path / "started"
    env = {**os.environ, "LUMBERGH_SHIP_REVIEWS": str(tmp_path / "reviews")}
    p = subprocess.Popen(
        [sys.executable, "-c", STOPPED_REVIEW, str(repo), str(started)],
        env=env, cwd=os.path.dirname(os.path.dirname(ship_review.__file__)),
        preexec_fn=lambda: (_default_signals(), signal.signal(signal.SIGHUP, signal.SIG_IGN)),
    )  # fmt: skip
    try:
        for _ in range(200):
            if started.exists():
                break
            time.sleep(0.05)
        p.send_signal(signal.SIGHUP)
        time.sleep(0.5)
        assert p.poll() is None  # still reviewing
        work = Path(started.read_text())
        p.send_signal(signal.SIGTERM)
        assert p.wait(timeout=20) == 128 + signal.SIGTERM
        assert not work.exists()
    finally:
        if p.poll() is None:
            p.kill()
