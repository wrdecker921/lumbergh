"""Tests for the /session/{name}/send tmux delivery paths."""

import asyncio

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from lumbergh.main import app

    return TestClient(app)


@pytest.fixture
def tmux_calls(monkeypatch):
    """Record tmux invocations and stub them out so no real tmux runs."""
    calls = []

    async def fake_run_tmux(*args, input_data=None, timeout=5.0):  # noqa: ARG001
        calls.append({"args": args, "input_data": input_data})
        if args[:1] == ("display-message",):
            return ""  # pane is not in copy-mode
        return ""

    import lumbergh.main as main

    monkeypatch.setattr(main, "_run_tmux", fake_run_tmux)
    return calls


def _paste_and_key_calls(calls):
    paste = next((c for c in calls if c["args"][:1] == ("paste-buffer",)), None)
    load = next((c for c in calls if c["args"][:1] == ("load-buffer",)), None)
    enter_key = any(c["args"][:1] == ("send-keys",) and "Enter" in c["args"] for c in calls)
    return load, paste, enter_key


class TestSendLongText:
    def test_enter_is_a_separate_key_not_buried_in_paste(self, client, tmux_calls):
        """Long text must submit: the Enter arrives as a real key press outside the
        bracketed paste, otherwise Claude Code treats a trailing newline in the paste
        as a literal newline and never submits."""
        long_text = "x" * 200
        resp = client.post(
            "/api/session/mysession/send",
            json={"text": long_text, "send_enter": True},
        )
        assert resp.status_code == 200

        load, paste, enter_key = _paste_and_key_calls(tmux_calls)
        assert paste is not None, "long text should use paste-buffer"

        # The trailing newline must NOT be embedded in the pasted buffer.
        assert load is not None
        assert not load["input_data"].endswith("\n"), (
            "newline embedded in bracketed paste is swallowed as a literal newline"
        )

        # Enter must be delivered as its own send-keys key press.
        assert enter_key, "Enter must be sent as a separate key to actually submit"


class TestSendShortText:
    def test_short_text_sends_separate_enter(self, client, tmux_calls):
        resp = client.post(
            "/api/session/mysession/send",
            json={"text": "hello", "send_enter": True},
        )
        assert resp.status_code == 200
        _, _, enter_key = _paste_and_key_calls(tmux_calls)
        assert enter_key, "Enter must be sent as a separate key to actually submit"


class TestSendAsPaste:
    def test_short_text_can_be_pasted(self, client, tmux_calls):
        """Claude Code turns a pasted picture path into an image; a typed one stays text."""
        resp = client.post(
            "/api/session/mysession/send",
            json={"text": "/shared/a.png ", "send_enter": False, "paste": True},
        )
        assert resp.status_code == 200
        load, paste, enter_key = _paste_and_key_calls(tmux_calls)
        assert load is not None
        assert load["input_data"] == "/shared/a.png "
        assert paste is not None
        assert "-p" in paste["args"]
        assert not enter_key


class FakeTmuxBuffers:
    """tmux's paste buffers, one for the whole server: named ones, and a stack of unnamed
    ones that paste-buffer takes the newest of when it is given no name."""

    def __init__(self, refuse_paste=False):
        self.named, self.unnamed, self.pasted = {}, [], {}
        self.refuse_paste = refuse_paste

    async def run(self, *args, input_data=None, timeout=5.0):  # noqa: ARG002
        await asyncio.sleep(0)  # every tmux command is a process: others get a turn
        name = args[args.index("-b") + 1] if "-b" in args else None
        if args[0] == "load-buffer":
            if name:
                self.named[name] = input_data
            else:
                self.unnamed.append(input_data)
        elif args[0] == "paste-buffer":
            if self.refuse_paste:
                raise HTTPException(status_code=500, detail="can't find pane")
            text = self.named.pop(name) if name else self.unnamed.pop()
            self.pasted[args[args.index("-t") + 1]] = text
        elif args[0] == "delete-buffer":
            self.named.pop(name)
        return ""


class TestSendsAtOnce:
    @pytest.mark.parametrize("texts", [("/a.png ", "/b.png "), ("a" * 200, "b" * 200)])
    async def test_each_session_gets_its_own_text(self, monkeypatch, texts):
        import lumbergh.main as main
        from lumbergh.models import SendInput

        tmux = FakeTmuxBuffers()
        monkeypatch.setattr(main, "_run_tmux", tmux.run)
        await asyncio.gather(
            *(
                main.send_to_session(name, SendInput(text=text, send_enter=False, paste=True))
                for name, text in zip(("one", "two"), texts, strict=True)
            )
        )
        assert tmux.pasted == {"one": texts[0], "two": texts[1]}

    async def test_a_refused_paste_leaves_no_buffer_behind(self, monkeypatch):
        import lumbergh.main as main
        from lumbergh.models import SendInput

        tmux = FakeTmuxBuffers(refuse_paste=True)
        monkeypatch.setattr(main, "_run_tmux", tmux.run)
        with pytest.raises(HTTPException):
            await main.send_to_session("gone", SendInput(text="/a.png ", paste=True))
        assert (tmux.named, tmux.unnamed) == ({}, [])
