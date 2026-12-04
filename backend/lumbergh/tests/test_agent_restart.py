"""Light restart: only the agent window, only when it will come back as a chat."""

import pytest

import lumbergh.agent_restart as ar

CHAT = [["claude", "--continue"]]
REMOTE = [["claude", "remote-control"]]


async def _no_sleep(_s):
    return None


def _setup(monkeypatch, argv_sequence):
    """agent_argvs returns successive values from argv_sequence (last one repeats)."""
    seq = list(argv_sequence)
    sent = []
    monkeypatch.setattr(ar, "agent_argvs", lambda _ref: seq.pop(0) if len(seq) > 1 else seq[0])
    monkeypatch.setattr(ar, "send_text", lambda ref, text: sent.append((ref, text)) or True)
    return sent


def test_remote_control_is_recognised():
    assert ar.is_remote_control(REMOTE)
    assert ar.is_remote_control([["claude", "remote"]])
    assert not ar.is_remote_control(CHAT)


async def test_exits_waits_then_relaunches_in_the_same_window(monkeypatch):
    # blocker check, then two polls still running, then gone.
    sent = _setup(monkeypatch, [CHAT, CHAT, CHAT, []])
    await ar.restart_agent("@7", "claude --continue || claude", sleep=_no_sleep)
    assert sent == [("@7", "/exit"), ("@7", "claude --continue || claude")]


async def test_never_types_the_launch_command_while_the_agent_is_still_up(monkeypatch):
    sent = _setup(monkeypatch, [CHAT])
    with pytest.raises(ar.RestartRefusedError, match="did not exit"):
        await ar.restart_agent("@7", "claude --continue", timeout=1.0, sleep=_no_sleep)
    assert sent == [("@7", "/exit")]


async def test_refuses_remote_control_without_touching_it(monkeypatch):
    sent = _setup(monkeypatch, [REMOTE])
    with pytest.raises(ar.RestartRefusedError, match="remote control"):
        await ar.restart_agent("@7", "claude --continue", sleep=_no_sleep)
    assert sent == []


async def test_refuses_when_no_agent_is_running(monkeypatch):
    sent = _setup(monkeypatch, [[]])
    with pytest.raises(ar.RestartRefusedError, match="no agent"):
        await ar.restart_agent("@7", "claude --continue", sleep=_no_sleep)
    assert sent == []


async def test_the_endpoint_refuses_a_busy_session(monkeypatch):
    import lumbergh.routers.sessions as sessions
    from lumbergh.idle_detector import SessionState
    from lumbergh.idle_monitor import idle_monitor

    monkeypatch.setattr(sessions, "get_live_sessions", lambda: {"s": {}})
    monkeypatch.setattr(idle_monitor, "get_state", lambda _n: SessionState.WORKING)
    called = []
    monkeypatch.setattr(ar, "restart_agent", lambda *a, **_k: called.append(a))

    with pytest.raises(sessions.HTTPException) as exc:
        await sessions.restart_agent("s")
    assert exc.value.status_code == 409
    assert called == []
