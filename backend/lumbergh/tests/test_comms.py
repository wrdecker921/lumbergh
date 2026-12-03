"""The who-prompted-whom log behind the session explorer's arrows."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import lumbergh.routers.agent as agent
from lumbergh import comms
from lumbergh.idle_detector import SessionState
from lumbergh.routers import comms as comms_router


@pytest.fixture(autouse=True)
def _empty_log():
    comms.clear()
    yield
    comms.clear()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(agent, "_live_names", lambda: ["s1", "s2"])
    monkeypatch.setattr(agent.idle_monitor, "get_state", lambda _n: SessionState.IDLE)
    monkeypatch.setattr(agent, "send_text", lambda _ref, _text: True)
    app = FastAPI()
    app.include_router(agent.router)
    app.include_router(comms_router.router)
    return TestClient(app)


def test_a_prompt_naming_its_sender_is_recorded(client):
    client.post("/api/agent/sessions/s1/prompt", json={"text": "go", "as_session": "s2"})

    events = client.get("/api/comms").json()["comms"]
    assert [(e["from"], e["to"]) for e in events] == [("s2", "s1")]


def test_an_anonymous_or_self_prompt_is_not_recorded(client):
    client.post("/api/agent/sessions/s1/prompt", json={"text": "go"})
    client.post("/api/agent/sessions/s1/prompt", json={"text": "go", "as_session": "s1"})

    assert client.get("/api/comms").json() == {"comms": []}


def test_the_log_is_capped():
    for i in range(comms.MAX_EVENTS + 50):
        comms.record("a", f"b{i}", now=1000.0)

    events = comms.recent(now=1000.0)
    assert len(events) == comms.MAX_EVENTS
    assert events[-1]["to"] == f"b{comms.MAX_EVENTS + 49}"


def test_recent_drops_events_outside_the_window():
    comms.record("a", "old", now=0.0)
    comms.record("a", "new", now=comms.WINDOW_SECS + 10.0)

    events = comms.recent(now=comms.WINDOW_SECS + 20.0)
    assert [e["to"] for e in events] == ["new"]
