"""The Anthropic API provider on current models: thinking first, refusals, retired IDs."""

import httpx
import pytest

from lumbergh.ai.providers import AnthropicProvider, get_provider


def fake_api(monkeypatch, body, sent=None, status=200):
    real = httpx.AsyncClient

    def handler(request):
        if sent is not None:
            sent.append(request)
        return httpx.Response(status, json=body)

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )


@pytest.mark.asyncio
async def test_the_answer_is_read_after_a_thinking_block(monkeypatch):
    sent = []
    fake_api(
        monkeypatch,
        {
            "stop_reason": "end_turn",
            "content": [
                {"type": "thinking", "thinking": ""},
                {"type": "text", "text": "Fixes a bug"},
            ],
        },
        sent,
    )
    assert await AnthropicProvider("k").complete("summarize") == "Fixes a bug"
    import json

    body = json.loads(sent[0].content)
    assert body["model"] == "claude-sonnet-5-6"
    assert body["output_config"] == {"effort": "low"}
    assert body["max_tokens"] == 4096  # room for thinking before the text, and a ceiling
    assert body["fallbacks"] == "default"
    assert sent[0].headers["anthropic-beta"] == "server-side-fallback-2026-07-01"
    assert not {"temperature", "top_p", "top_k", "thinking", "tools"} & set(body)


@pytest.mark.asyncio
async def test_several_text_blocks_join_and_fallback_blocks_are_skipped(monkeypatch):
    fake_api(
        monkeypatch,
        {
            "stop_reason": "end_turn",
            "content": [
                {"type": "fallback", "model": "claude-sonnet-5-5"},
                {"type": "text", "text": "Fixes "},
                {"type": "thinking", "thinking": ""},
                {"type": "text", "text": "a bug"},
            ],
        },
    )
    assert await AnthropicProvider("k").complete("summarize") == "Fixes a bug"


@pytest.mark.asyncio
async def test_a_refusal_names_its_category(monkeypatch):
    fake_api(
        monkeypatch,
        {"stop_reason": "refusal", "stop_details": {"category": "cyber"}, "content": []},
    )
    with pytest.raises(RuntimeError, match="refusal: cyber"):
        await AnthropicProvider("k").complete("summarize")


@pytest.mark.asyncio
async def test_an_api_error_says_what_the_api_said_and_not_the_key(monkeypatch):
    fake_api(
        monkeypatch,
        {"type": "error", "error": {"type": "not_found_error", "message": "model: nope"}},
        status=404,
    )
    with pytest.raises(RuntimeError) as e:
        await AnthropicProvider("sk-secret", model="nope").complete("summarize")
    assert "404" in str(e.value)
    assert "not_found_error: model: nope" in str(e.value)
    assert "sk-secret" not in str(e.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stop", "said"),
    [("refusal", "declined"), ("max_tokens", "ran out of tokens"), ("end_turn", "no answer")],
)
async def test_no_text_says_why(monkeypatch, stop, said):
    fake_api(
        monkeypatch,
        {
            "stop_reason": stop,
            "stop_details": None,
            "content": [{"type": "thinking", "thinking": ""}],
        },
    )
    with pytest.raises(RuntimeError, match=said):
        await AnthropicProvider("k").complete("summarize")


def test_a_retired_model_saved_in_settings_runs_as_its_successor():
    for old, new in (
        ("claude-sonnet-4-20250514", "claude-sonnet-5-6"),
        ("claude-3-5-haiku-20241022", "claude-haiku-5-5"),
    ):
        p = get_provider({"provider": "anthropic", "providers": {"anthropic": {"model": old}}})
        assert p.model == new
    p = get_provider({"provider": "anthropic", "providers": {"anthropic": {}}})
    assert p.model == "claude-sonnet-5-6"


def test_the_settings_page_shows_the_successor_of_a_saved_retired_model(monkeypatch):
    from lumbergh.routers import settings as settings_router

    class Table:
        def all(self):
            return [{"ai": {"providers": {"anthropic": {"model": "claude-opus-4-20250514"}}}}]

    monkeypatch.setattr(settings_router, "settings_table", Table())
    monkeypatch.setattr(settings_router, "_ensure_installation_id", lambda: None)
    got = settings_router.get_settings()["ai"]["providers"]["anthropic"]["model"]
    assert got == "claude-opus-5-6"


@pytest.mark.asyncio
async def test_a_reply_cut_off_midway_is_not_passed_off_as_whole(monkeypatch):
    fake_api(
        monkeypatch, {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "Fix"}]}
    )
    with pytest.raises(RuntimeError, match="ran out of tokens"):
        await AnthropicProvider("k").complete("summarize")


@pytest.mark.asyncio
async def test_a_stray_space_around_the_key_is_trimmed(monkeypatch):
    sent = []
    fake_api(
        monkeypatch, {"stop_reason": "end_turn", "content": [{"type": "text", "text": "ok"}]}, sent
    )
    await AnthropicProvider(" sk-x \n").complete("summarize")
    assert sent[0].headers["x-api-key"] == "sk-x"
