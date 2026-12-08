"""The dev sandbox backend watches sessions but never acts on them by itself."""

from fastapi.testclient import TestClient

import lumbergh.idle_monitor as im
from lumbergh.idle_detector import SessionState


async def _noop(*_a, **_k):
    return None


async def test_observe_only_never_drives_a_babysat_session(monkeypatch):
    monitor = im.IdleMonitor()
    monitor.observe_only = True
    driven = []

    async def stub_capture(_n):
        return ["frame"]

    async def record_drive(name):
        driven.append(name)

    monkeypatch.setattr(monitor, "_burst_capture", stub_capture)
    monkeypatch.setattr(monitor, "_persist_state", _noop)
    monkeypatch.setattr(monitor, "_maybe_drive_babysit", record_drive)
    monkeypatch.setattr(im, "capture_pane_title", lambda _n: "")
    monkeypatch.setattr(im, "capture_pane_geometry", lambda _n: "100x40")
    monkeypatch.setattr(im.session_attention, "persist", _noop)
    monkeypatch.setattr(im.session_attention, "mark_attention", lambda *_a: None)
    monkeypatch.setattr(im.session_attention, "clear_unseen", lambda _n: None)
    monkeypatch.setattr(monitor, "_classify_burst", lambda *_a, **_k: SessionState.IDLE)

    await monitor._check_session("s")

    assert monitor.get_state("s") is SessionState.IDLE  # it still watches
    assert driven == []  # but never acts


def test_observe_only_never_asks_the_question_llm(monkeypatch):
    monitor = im.IdleMonitor()
    monitor.observe_only = True
    monkeypatch.setattr(monitor, "_question_detection_enabled", lambda: True)
    monitor._state_since["s"] = 0.0
    monkeypatch.setattr(im.time, "time", lambda: 10_000.0)
    monitor._states["s"] = SessionState.IDLE

    monitor._update_question_detection("s", SessionState.IDLE)

    assert monitor._question_inflight == set()
    assert monitor._question_tasks == set()


def test_prod_reports_it_is_not_the_sandbox(monkeypatch):
    from lumbergh import constants
    from lumbergh.main import app

    # Whatever environment the suite runs in (e.g. under the dev sandbox itself).
    monkeypatch.setattr(constants, "DEV_SANDBOX", False)

    # No `with`: entering the client would run the app's lifespan, which installs the
    # SessionStart hook into the real ~/.claude/settings.json.
    client = TestClient(app)
    assert client.get("/api/sandbox").json() == {"sandbox": False, "dataDir": None}
