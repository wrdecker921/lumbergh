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


def test_sends_carry_an_id_and_no_end_until_one_comes():
    comms.record("a", "b", now=10.0)

    (e,) = comms.recent(now=11.0)
    assert e["id"].startswith("s")
    assert (e["ended_at"], e["why"]) == (None, None)


def test_three_senders_take_turns_with_one_receiver():
    """QUA-348: once the receiver finishes A and starts on B, A's send is over and B's
    is not, though the receiver is working the whole time."""
    a = comms.record("builder-a", "neon", now=100.0)
    # neon works on A, then goes idle: the idle monitor ends what was sent before.
    comms.end_for_receiver("neon", comms.RECEIVER_IDLE, now=400.0)
    b = comms.record("builder-b", "neon", now=410.0)

    by_id = {e["id"]: e for e in comms.recent(now=420.0)}
    assert (by_id[a["id"]]["ended_at"], by_id[a["id"]]["why"]) == (400.0, comms.RECEIVER_IDLE)
    assert by_id[b["id"]]["ended_at"] is None

    comms.end_for_receiver("neon", comms.RECEIVER_IDLE, now=700.0)
    c = comms.record("builder-c", "neon", now=710.0)
    by_id = {e["id"]: e for e in comms.recent(now=720.0)}
    assert by_id[b["id"]]["ended_at"] == 700.0
    assert by_id[c["id"]]["ended_at"] is None


def test_idle_ends_only_sends_made_before_it():
    comms.record("a", "neon", now=500.0)

    assert comms.end_for_receiver("neon", comms.RECEIVER_IDLE, now=499.0) == []
    assert comms.recent(now=501.0)[0]["ended_at"] is None


def test_a_newer_send_supersedes_an_open_one_to_the_same_receiver():
    first = comms.record("a", "neon", now=1.0)
    comms.record("b", "neon", now=2.0)
    comms.record("a", "other", now=3.0)

    by_id = {e["id"]: e for e in comms.recent(now=4.0)}
    assert by_id[first["id"]]["why"] == comms.SUPERSEDED
    assert sum(1 for e in by_id.values() if e["ended_at"] is None) == 2


def test_an_explicit_end_by_id():
    e = comms.record("a", "neon", now=1.0)

    assert comms.end(e["id"], comms.END_LINE, now=5.0)
    assert not comms.end(e["id"], comms.END_LINE, now=6.0)  # already over
    assert comms.recent(now=7.0)[0]["why"] == comms.END_LINE
