"""A session's explorer group lives with the session, so every browser agrees."""

import pytest
from pydantic import ValidationError

from lumbergh.models import SessionUpdate
from lumbergh.routers.sessions import _apply_session_updates


def test_setting_a_kind_stores_it():
    record = {"name": "s"}
    _apply_session_updates(record, SessionUpdate(kind="research"))
    assert record["kind"] == "research"


def test_an_empty_kind_hands_the_session_back_to_the_rules():
    record = {"name": "s", "kind": "journal"}
    _apply_session_updates(record, SessionUpdate(kind=""))
    assert "kind" not in record


def test_an_update_without_kind_leaves_it_alone():
    record = {"name": "s", "kind": "journal"}
    _apply_session_updates(record, SessionUpdate(displayName="x"))
    assert record["kind"] == "journal"


def test_an_unknown_kind_is_rejected():
    with pytest.raises(ValidationError):
        SessionUpdate(kind="misc")


async def test_the_sessions_list_carries_each_kind(monkeypatch):
    import lumbergh.routers.sessions as sessions

    monkeypatch.setattr(sessions, "_cleanup_stale_scratch", lambda: None)
    monkeypatch.setattr(sessions, "_reap_dead_worktree_sessions", lambda: None)
    monkeypatch.setattr(sessions, "get_live_sessions", lambda: {"a": {"alive": True}, "orphan": {}})
    monkeypatch.setattr(
        sessions, "get_stored_sessions", lambda: {"a": {"workdir": "/w", "kind": "journal"}}
    )
    monkeypatch.setattr(sessions, "get_session_status", lambda _n: {})
    monkeypatch.setattr(sessions.session_attention, "forget_missing", lambda _live: None)

    result = await sessions.list_sessions()
    rows = result["sessions"] if isinstance(result, dict) else result
    by_name = {r["name"]: r for r in rows}
    assert by_name["a"]["kind"] == "journal"
    assert by_name["orphan"]["kind"] is None
