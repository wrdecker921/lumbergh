"""Claude's last reply, sent on the Stop hook, becomes the session's "worked on" line."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

import lumbergh.routers.agent as agent
from lumbergh import hook_state, last_reply
from lumbergh.routers.sessions import get_session_status


def test_shorten_makes_one_plain_line():
    text = "## Done\n\n**Renamed** the `ship` skill — see [the PR](http://x).\n\n- tests pass\n"
    assert last_reply.shorten(text) == "Done Renamed the ship skill — see the PR. tests pass"


def test_shorten_drops_code_blocks():
    assert last_reply.shorten("Ran it:\n```\nlong output\n```\nAll green.") == "Ran it: All green."


def test_shorten_cuts_long_replies_at_a_word():
    out = last_reply.shorten("word " * 200)
    assert len(out) <= last_reply.MAX_CHARS
    assert out.endswith("word…")


def test_stop_with_a_message_is_stored_and_served(monkeypatch):
    monkeypatch.setattr(agent, "_live_names", lambda: ["s"])
    app = FastAPI()
    app.include_router(agent.router)
    client = TestClient(app)
    try:
        r = client.post(
            "/api/agent/sessions/s/hook-event",
            json={"hook_event_name": "Stop", "last_message": "**Fixed** the login redirect."},
        )
        assert r.status_code == 200
        status = get_session_status("s")
        assert status["lastReply"] == "Fixed the login redirect."
        assert status["lastReplyAt"]
    finally:
        hook_state.reset()


def test_sessions_without_the_hook_have_none():
    status = get_session_status("never-hooked")
    assert status["lastReply"] is None
    assert status["lastReplyAt"] is None


def test_a_blank_reply_keeps_the_previous_one():
    last_reply.record("s", "First thing done.")
    assert last_reply.record("s", "```\nonly code\n```") is None
    assert last_reply.get("s")[0] == "First thing done."


def test_prompts_and_finished_turns_stamp_activity(monkeypatch):
    monkeypatch.setattr(agent, "_live_names", lambda: ["s"])
    app = FastAPI()
    app.include_router(agent.router)
    client = TestClient(app)
    try:
        assert get_session_status("s")["lastActivityAt"] is None
        client.post("/api/agent/sessions/s/hook-event", json={"hook_event_name": "PostToolUse"})
        assert get_session_status("s")["lastActivityAt"] is None  # tool calls don't count
        client.post(
            "/api/agent/sessions/s/hook-event", json={"hook_event_name": "UserPromptSubmit"}
        )
        first = get_session_status("s")["lastActivityAt"]
        assert first
        client.post("/api/agent/sessions/s/hook-event", json={"hook_event_name": "Stop"})
        assert get_session_status("s")["lastActivityAt"] >= first
    finally:
        hook_state.reset()
