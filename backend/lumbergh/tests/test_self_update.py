"""The automatic update (QUA-325): when it runs, what it refuses, and what the page is told.
lb-ship-verify and lb-update themselves are run for real in test_lb_update.py."""

import asyncio
import subprocess

import pytest

from lumbergh import self_update as su


@pytest.fixture
def here(monkeypatch, tmp_path):
    monkeypatch.setattr(su, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(su, "DEV_SANDBOX", False)
    monkeypatch.setattr(su, "SHIP_KEY", tmp_path / "no-ship-key")
    monkeypatch.delenv("LUMBERGH_AUTO_UPDATE", raising=False)
    return tmp_path


def _verify(monkeypatch, code, out="", err=""):
    def fake_run(args, **_kw):
        return subprocess.CompletedProcess(args, code, stdout=out, stderr=err)

    monkeypatch.setattr(su.subprocess, "run", fake_run)


def _repo(monkeypatch, head="aaa", packages=""):
    def fake_git(*args):
        if args[0] == "rev-parse":
            return head
        if args[0] == "diff":
            return packages
        if args[0] == "log":
            return "bbb1 feat: x\nbbb2 fix: y"
        raise AssertionError(args)

    monkeypatch.setattr(su, "_git", fake_git)


@pytest.mark.usefixtures("here")
def test_off_by_default_and_on_with_the_file():
    assert su.enabled()[0] is False
    su.switch_file().touch()
    assert su.enabled()[0] is True


def test_never_on_the_machine_that_ships(here, monkeypatch):
    su.switch_file().touch()
    key = here / "ship-signing"
    key.touch()
    monkeypatch.setattr(su, "SHIP_KEY", key)
    on, why = su.enabled()
    assert on is False
    assert "ships" in why


@pytest.mark.usefixtures("here")
def test_env_zero_wins_over_the_file(monkeypatch):
    su.switch_file().touch()
    monkeypatch.setenv("LUMBERGH_AUTO_UPDATE", "0")
    assert su.enabled()[0] is False


@pytest.mark.usefixtures("here")
def test_off_in_a_dev_sandbox(monkeypatch):
    su.switch_file().touch()
    monkeypatch.setattr(su, "DEV_SANDBOX", True)
    assert su.enabled()[0] is False


@pytest.mark.usefixtures("here")
def test_a_verified_newer_ship_is_ready(monkeypatch):
    _verify(monkeypatch, 0, out="ccc ship/2026-12-25-1\n")
    _repo(monkeypatch)
    plan = su.check()
    assert plan["state"] == "ready"
    assert plan["from"] == "aaa"
    assert plan["to"] == "ccc"
    assert plan["subjects"] == ["bbb1 feat: x", "bbb2 fix: y"]


@pytest.mark.usefixtures("here")
def test_a_changed_package_stops_and_asks(monkeypatch):
    _verify(monkeypatch, 0, out="ccc ship/2026-12-25-1\n")
    _repo(monkeypatch, packages="frontend/package-lock.json")
    plan = su.check()
    assert plan["state"] == "needs-you"
    assert plan["packages"] == ["frontend/package-lock.json"]


@pytest.mark.usefixtures("here")
def test_a_refusal_is_passed_on_in_one_line(monkeypatch):
    _verify(monkeypatch, 1, err="skipped ship/x: its signature does not match the trusted key\n")
    _repo(monkeypatch)
    plan = su.check()
    assert plan == {
        "state": "refused",
        "reason": "skipped ship/x: its signature does not match the trusted key",
    }


@pytest.mark.usefixtures("here")
def test_nothing_newer_and_not_set_up(monkeypatch):
    _verify(monkeypatch, 4)
    assert su.check()["state"] == "current"
    _verify(monkeypatch, 3, err="ships are not verified on this machine: no x\n")
    assert su.check()["state"] == "not-verified"


@pytest.mark.usefixtures("here")
def test_a_busy_session_holds_the_restart(monkeypatch):
    _verify(monkeypatch, 0, out="ccc ship/2026-12-25-1\n")
    _repo(monkeypatch)
    monkeypatch.setattr(su, "busy_reason", lambda: "1 session(s) mid-turn")
    monkeypatch.setattr(su, "EVERY", 0)
    started = []
    monkeypatch.setattr(su, "start_update", lambda plan: started.append(plan))
    asyncio.run(su.run_once())
    assert started == []
    assert su.read_state()["state"] == "waiting"


@pytest.mark.usefixtures("here")
def test_idle_starts_the_update_and_a_failed_one_is_reported(monkeypatch):
    _verify(monkeypatch, 0, out="ccc ship/2026-12-25-1\n")
    _repo(monkeypatch)
    monkeypatch.setattr(su, "busy_reason", lambda: None)

    class Done:
        def wait(self, _timeout):
            return 1  # lb-update stopped before the restart (a failed build, put back)

    def fake_start(plan):
        su.write_state({**plan, "state": "updating"})
        return Done()

    monkeypatch.setattr(su, "start_update", fake_start)
    asyncio.run(su.run_once())
    assert su.read_state()["state"] == "failed"


@pytest.mark.usefixtures("here")
def test_after_the_restart_the_page_is_told_what_changed_and_how_to_go_back(monkeypatch):
    su.write_state({"state": "updating", "from": "aaa111", "to": "ccc", "subjects": ["x"]})
    _repo(monkeypatch, head="ccc")
    su.settle()
    state = su.read_state()
    assert state["state"] == "updated"
    assert "git reset --keep aaa111" in state["rollback"]
    assert "lb-update --no-pull" in state["rollback"]
    su.mark_seen()
    assert su.read_state()["seen"] is True


@pytest.mark.usefixtures("here")
def test_an_update_that_was_put_back_reads_as_failed(monkeypatch):
    su.write_state({"state": "updating", "from": "aaa", "to": "ccc"})
    _repo(monkeypatch, head="aaa")
    su.settle()
    assert su.read_state()["state"] == "failed"


def test_busy_reason_sees_a_working_session(monkeypatch):
    from lumbergh import gripe, review, review_loop, review_queue
    from lumbergh.idle_detector import SessionState
    from lumbergh.idle_monitor import idle_monitor

    monkeypatch.setattr(idle_monitor, "live_targets", lambda: ["a", "b"])
    monkeypatch.setattr(
        idle_monitor,
        "get_state",
        lambda t: SessionState.WORKING if t == "b" else SessionState.IDLE,
    )
    assert su.busy_reason() == "1 session(s) mid-turn"
    monkeypatch.setattr(idle_monitor, "get_state", lambda _t: SessionState.IDLE)
    monkeypatch.setattr(review, "busy", lambda: False)
    monkeypatch.setattr(review_queue, "running", lambda: False)
    monkeypatch.setattr(review_loop, "any_running", lambda: False)
    monkeypatch.setattr(gripe, "is_sending", lambda: True)
    assert su.busy_reason() == "a gripe is being sent"
    monkeypatch.setattr(gripe, "is_sending", lambda: False)
    assert su.busy_reason() is None


@pytest.mark.usefixtures("here")
def test_the_quiet_check_after_a_restart_keeps_the_unseen_notice(monkeypatch):
    su.write_state({"state": "updating", "from": "aaa111", "to": "ccc", "seen": False})
    _repo(monkeypatch, head="ccc")
    su.settle()
    _verify(monkeypatch, 4)
    asyncio.run(su.run_once())
    assert su.read_state()["state"] == "updated"
    su.mark_seen()
    asyncio.run(su.run_once())
    assert su.read_state()["state"] == "current"


@pytest.mark.usefixtures("here")
def test_a_ship_that_failed_here_is_not_tried_again(monkeypatch):
    su.write_state({"state": "updating", "from": "aaa", "to": "ccc"})
    _repo(monkeypatch, head="aaa")
    su.settle()
    _verify(monkeypatch, 0, out="ccc ship/2026-12-25-1\n")
    assert su.check()["state"] == "skipped"
    _verify(monkeypatch, 0, out="ddd ship/2026-12-25-2\n")
    assert su.check()["state"] == "ready"


@pytest.mark.usefixtures("here")
def test_needs_you_stays_dismissed_after_ok(monkeypatch):
    _verify(monkeypatch, 0, out="ccc ship/2026-12-25-1\n")
    _repo(monkeypatch, packages="backend/uv.lock")
    asyncio.run(su.run_once())
    assert su.read_state()["seen"] is False
    su.mark_seen()
    asyncio.run(su.run_once())
    assert su.read_state()["seen"] is True


@pytest.mark.usefixtures("here")
def test_the_update_runs_only_the_approved_ship(monkeypatch):
    seen = {}

    def fake_popen(args, **_kw):
        seen["args"] = args
        return

    monkeypatch.setattr(su.subprocess, "Popen", fake_popen)
    su.start_update({"from": "aaa", "to": "c" * 40, "tag": "ship/x"})
    assert seen["args"][1:] == ["--to", "c" * 40]


@pytest.mark.usefixtures("here")
def test_already_on_the_newest_signed_ship_does_nothing(monkeypatch):
    # lb-ship-verify names the commit that runs here: no update is started, nothing rebuilt.
    _verify(monkeypatch, 0, out="aaa ship/2026-12-26-1\n")
    _repo(monkeypatch, head="aaa")
    started = []
    monkeypatch.setattr(su, "start_update", lambda plan: started.append(plan))
    monkeypatch.setattr(su, "busy_reason", lambda: None)
    asyncio.run(su.run_once())
    assert started == []
    assert su.read_state()["state"] == "current"


def test_busy_reason_skips_only_the_shipping_window(monkeypatch):
    # The ship runs from one window: that window is skipped, its sibling windows are not.
    from lumbergh.idle_detector import SessionState
    from lumbergh.idle_monitor import idle_monitor

    monkeypatch.setattr(idle_monitor, "live_targets", lambda: ["proj", "proj:2"])
    monkeypatch.setattr(idle_monitor, "get_state", lambda _t: SessionState.WORKING)
    assert su.busy_reason(except_session="proj") == "1 session(s) mid-turn"
    assert su.busy_reason(except_session="proj:2") == "1 session(s) mid-turn"
    monkeypatch.setattr(idle_monitor, "live_targets", lambda: ["proj:2"])
    assert su.busy_reason(except_session="proj:2") is None
