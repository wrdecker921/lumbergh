"""What a session runs on (QUA-342): provider always, model only where Lumbergh knows it."""

import json

from lumbergh import session_model
from lumbergh.session_identity import Identity, write


def _transcript(path, *entries, pad=0):
    lines = [json.dumps(e) for e in entries]
    if pad:
        lines.insert(0, json.dumps({"type": "user", "message": {"content": "x" * pad}}))
    path.write_text("\n".join(lines) + "\n")
    return path


def _assistant(model):
    return {"type": "assistant", "message": {"model": model, "content": []}}


def _record(store, name, transcript):
    write(
        name,
        Identity(
            session_id="s1",
            transcript_path=str(transcript),
            cwd="/work",
            source="startup",
            written_at=1.0,
        ),
        store=store,
    )


def test_provider_is_the_stored_one_else_the_default():
    assert session_model.provider({"agent_provider": "agy"}, "claude-code") == "agy"
    # A session created on the default stores no provider; it still runs on one.
    assert session_model.provider({"agent_provider": None}, "gemini-cli") == "gemini-cli"
    assert session_model.provider({"agent_provider": None}, None) == "claude-code"


def test_no_provider_for_a_tmux_session_lumbergh_only_touched():
    # Opening or pausing an orphan stores a row without agent_provider; nothing launched it.
    assert session_model.provider({"name": "x", "lastUsedAt": "t"}, "claude-code") is None
    assert session_model.provider({"name": "x", "workdir": "/w"}, "claude-code") is None


def test_provider_keeps_an_unknown_key_raw():
    # QUA-338: a removed provider is shown as its key, never relabelled as another.
    assert session_model.provider({"agent_provider": "gone-cli"}, "claude-code") == "gone-cli"
    assert session_model.provider({"agent_provider": None}, "gone-cli") == "gone-cli"


def test_pr_review_without_a_provider_runs_claude_whatever_the_default():
    meta = {"type": "pr_review", "agent_provider": None}
    assert session_model.provider(meta, "agy") == "claude-code"


def test_model_is_the_last_assistant_reply(tmp_path):
    t = _transcript(
        tmp_path / "t.jsonl",
        _assistant("claude-sonnet-5-6"),
        {"type": "user", "message": {"content": "/model opus"}},
        _assistant("claude-opus-5-5"),
        _assistant("<synthetic>"),
        {"type": "system"},
    )
    _record(tmp_path, "s", t)
    assert session_model.model("s", "claude-code", store=tmp_path) == "claude-opus-5-5"


def test_no_model_for_other_harnesses_even_with_a_stale_claude_transcript(tmp_path):
    _record(tmp_path, "s", _transcript(tmp_path / "t.jsonl", _assistant("claude-opus-5-5")))
    assert session_model.model("s", "agy", store=tmp_path) is None
    assert session_model.model("s", "gone-cli", store=tmp_path) is None


def test_no_model_without_a_recorded_transcript(tmp_path):
    assert session_model.model("never-started", "claude-code", store=tmp_path) is None
    _record(tmp_path, "s", tmp_path / "missing.jsonl")
    assert session_model.model("s", "claude-code", store=tmp_path) is None


def test_no_model_when_no_reply_yet_or_the_name_is_not_an_id(tmp_path):
    _record(tmp_path, "a", _transcript(tmp_path / "a.jsonl", {"type": "user", "message": {}}))
    assert session_model.model("a", "claude-code", store=tmp_path) is None
    _record(tmp_path, "b", _transcript(tmp_path / "b.jsonl", _assistant("two words <b>")))
    assert session_model.model("b", "claude-code", store=tmp_path) is None


def test_reads_only_the_tail_of_a_long_transcript(tmp_path):
    t = _transcript(tmp_path / "t.jsonl", _assistant("claude-opus-5-5"), pad=4 * session_model.TAIL)
    _record(tmp_path, "s", t)
    assert t.stat().st_size > 4 * session_model.TAIL
    assert session_model.model("s", "claude-code", store=tmp_path) == "claude-opus-5-5"


def test_finds_a_reply_behind_one_line_bigger_than_the_tail(tmp_path):
    big = {"type": "user", "message": {"content": "x" * (2 * session_model.TAIL)}}
    t = _transcript(tmp_path / "t.jsonl", _assistant("claude-opus-5-5"), big)
    _record(tmp_path, "s", t)
    assert session_model.model("s", "claude-code", store=tmp_path) == "claude-opus-5-5"


def test_keeps_the_model_it_saw_when_a_line_outgrows_every_tail(tmp_path):
    t = _transcript(tmp_path / "t.jsonl", _assistant("claude-opus-5-5"))
    _record(tmp_path, "s", t)
    assert session_model.model("s", "claude-code", store=tmp_path) == "claude-opus-5-5"
    with t.open("a") as f:
        f.write(json.dumps({"type": "user", "message": {"content": "x" * session_model.MAX_TAIL}}))
        f.write("\n")
    assert session_model.model("s", "claude-code", store=tmp_path) == "claude-opus-5-5"


def test_rereads_only_when_the_transcript_changes(tmp_path, monkeypatch):
    t = _transcript(tmp_path / "t.jsonl", _assistant("claude-sonnet-5-6"))
    _record(tmp_path, "s", t)
    reads = []
    real = session_model._read_tail
    monkeypatch.setattr(
        session_model, "_read_tail", lambda p, n, t: reads.append(p) or real(p, n, t)
    )
    assert session_model.model("s", "claude-code", store=tmp_path) == "claude-sonnet-5-6"
    assert session_model.model("s", "claude-code", store=tmp_path) == "claude-sonnet-5-6"
    assert len(reads) == 1
    with t.open("a") as f:
        f.write(json.dumps(_assistant("claude-opus-5-5")) + "\n")
    assert session_model.model("s", "claude-code", store=tmp_path) == "claude-opus-5-5"
    assert len(reads) == 2


async def test_the_sessions_list_says_what_each_session_runs_on(monkeypatch):
    import lumbergh.routers.sessions as sessions
    import lumbergh.routers.settings as settings_router

    monkeypatch.setattr(sessions, "_cleanup_stale_scratch", lambda: None)
    monkeypatch.setattr(sessions, "_reap_dead_worktree_sessions", lambda: None)
    monkeypatch.setattr(
        sessions, "get_live_sessions", lambda: {"a": {}, "b": {}, "orphan": {"alive": True}}
    )
    monkeypatch.setattr(
        sessions,
        "get_stored_sessions",
        lambda: {
            "a": {"workdir": "/w", "agent_provider": None},
            "b": {"workdir": "/w", "agent_provider": "agy"},
            "touched": {"workdir": "/w", "lastUsedAt": "t"},
        },
    )
    monkeypatch.setattr(sessions, "get_session_status", lambda _n: {})
    monkeypatch.setattr(sessions.session_attention, "forget_missing", lambda _live: None)
    monkeypatch.setattr(settings_router, "get_settings", lambda: {"defaultAgent": "claude-code"})
    asked = []
    monkeypatch.setattr(
        session_model,
        "models",
        lambda agents: asked.append(dict(agents)) or dict.fromkeys(agents, "claude-opus-5-5"),
    )

    rows = {r["name"]: r for r in (await sessions.list_sessions())["sessions"]}

    assert (rows["a"]["agent"], rows["a"]["model"], rows["a"]["agentProvider"]) == (
        "claude-code",
        "claude-opus-5-5",
        None,
    )
    assert (rows["b"]["agent"], rows["b"]["model"]) == ("agy", None)
    assert (rows["orphan"]["agent"], rows["orphan"]["model"]) == (None, None)
    assert (rows["touched"]["agent"], rows["touched"]["model"]) == (None, None)
    assert asked == [{"a": "claude-code"}]  # only Claude sessions are read
