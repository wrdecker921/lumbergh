"""`lb work backfill`: work-feed events rebuilt from transcripts, git and logs."""

import json
import os
import subprocess

import pytest

from lumbergh import work_backfill as wb

T = 1_800_000_000.0


def iso(t: float) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(t, tz=UTC).isoformat().replace("+00:00", "Z")


def git(cwd, *args, at=None):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}  # fmt: skip
    if at is not None:
        env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = f"@{int(at)} +0000"
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout


def line(kind, t, **body):
    return json.dumps({"type": kind, "timestamp": iso(t), "cwd": "x", **body})


def prompt(t, text):
    return line("user", t, message={"role": "user", "content": text})


def tool(t, tid, command):
    return line("assistant", t, message={"role": "assistant", "content": [
        {"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": command}}]})  # fmt: skip


def result(t, tid, text):
    return line("user", t, message={"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "content": text}]})  # fmt: skip


def turn_end(t, text):
    return line("assistant", t, message={"role": "assistant", "stop_reason": "end_turn",
                                         "content": [{"type": "text", "text": text}]})  # fmt: skip


@pytest.fixture
def world(tmp_path, monkeypatch):
    """prod (repo session "lumbergh"), worktree qua-1-alpha off it, a reviewer with no
    transcript (neon-rev), transcripts, a ship tag and a SHIP receipt."""
    prod = tmp_path / "prod"
    prod.mkdir()
    git(prod, "init", "-q", "-b", "main")
    git(prod, "commit", "-q", "--allow-empty", "-m", "base", at=T - 100)
    wt = tmp_path / "wt"
    git(prod, "worktree", "add", "-q", "-b", "feature/qua-1-alpha", str(wt), at=T)
    (wt / "a.txt").write_text("a\n")
    git(wt, "add", "a.txt")
    git(wt, "commit", "-q", "-m", "feat: the alpha change", at=T + 250)
    git(prod, "merge", "-q", "--ff-only", "feature/qua-1-alpha", at=T + 490)
    git(prod, "tag", "-a", "ship/2099-01-01-1", "-m", "ship", at=T + 500)
    tree = git(wt, "rev-parse", "HEAD^{tree}").strip()
    receipts = tmp_path / "ship-reviews"
    receipts.mkdir()
    (receipts / tree).write_text("SHIP\nbase=x\nfine\n")
    os.utime(receipts / tree, (T + 450, T + 450))
    monkeypatch.setenv("LUMBERGH_SHIP_REVIEWS", str(receipts))

    config = tmp_path / "config"
    (config / "reviews").mkdir(parents=True)
    (config / "sessions.json").write_text(json.dumps({"sessions": {
        "1": {"name": "lumbergh", "type": "direct", "workdir": str(prod)},
        "2": {"name": "qua-1-alpha", "type": "worktree", "workdir": str(wt),
              "worktree_parent_repo": str(prod), "worktree_branch": "feature/qua-1-alpha"},
        "3": {"name": "neon-rev", "type": "direct", "workdir": str(tmp_path / "neon")},
    }}))  # fmt: skip
    (config / "worktrees.json").write_text(json.dumps({"worktrees": {"1": {
        "path": str(wt), "branch": "feature/qua-1-alpha", "parent_repo": str(prod),
        "created_at": iso(T)}}}))  # fmt: skip
    (config / "reviews" / "log.jsonl").write_text("")

    claude = tmp_path / "claude"
    folder = claude / next(iter(wb.project_dir_names(str(wt))))
    folder.mkdir(parents=True)
    (folder / "s1.jsonl").write_text("\n".join([
        prompt(T + 10, "Do QUA-1: the alpha change."),
        tool(T + 20, "t1", 'timeout 150 lb-send neon-rev "[qua-1 r1] Comment-only review of the alpha diff"'),
        result(T + 25, "t1", "Exit code 124"),
        tool(T + 30, "t2", "for i in 1 2; do tmux capture-pane -p -t neon-rev; done"),
        result(T + 200, "t2", "[qua-1 r1] Comment-only...\n1. a.txt:1 MUST FIX: a typo\nDO NOT SHIP\nEND qua-1 r1\n"),
        turn_end(T + 210, "Fixed the typo neon found. Then I re-ran the tests."),
        prompt(T + 300, "From lumbergh: please also check the docs"),
        turn_end(T + 400, "Docs checked.\n\nNEEDS FROM BILLY\n- pick a name for the flag"),
    ]))  # fmt: skip
    os.utime(folder / "s1.jsonl", (T + 400, T + 400))
    return {"config": config, "claude": claude}


def run(world, since=T + 5, until=T + 600):
    return wb.backfill(since, until, config_dir=world["config"], claude_dir=world["claude"])


def test_opens_with_a_snapshot_of_what_was_known_then(world):
    events, _ = run(world)
    snap = events[0]
    assert (snap["type"], snap["t"], snap["src"]) == ("snapshot", T + 5, "backfill")
    assert {s["name"] for s in snap["sessions"]} >= {"qua-1-alpha", "lumbergh"}
    (item,) = snap["items"]
    assert (item["item"], item["stage"]) == ("qua-1-alpha", "next")
    assert all(e["src"] == "backfill" for e in events)
    assert [e["t"] for e in events] == sorted(e["t"] for e in events)


def test_a_prompt_is_working_and_a_turn_end_is_idle_with_its_blurb(world):
    events, _ = run(world)
    states = [
        (e["t"], e["state"])
        for e in events
        if e["type"] == "session" and e["name"] == "qua-1-alpha"
    ]
    assert (T + 10, "working") in states
    assert (T + 210, "idle") in states
    blurbs = [e["text"] for e in events if e["type"] == "blurb" and e["name"] == "qua-1-alpha"]
    assert "Fixed the typo neon found." in blurbs


def test_a_send_to_a_reviewer_with_no_transcript_is_a_review_round(world):
    events, summary = run(world)
    (send,) = [e for e in events if e["type"] == "send" and e["to"] == "neon-rev"]
    assert (send["from"], send["t"], send["label"]) == ("qua-1-alpha", T + 20, "review_request")
    (end,) = [e for e in events if e["type"] == "send_end" and e["id"] == send["id"]]
    assert (end["t"], end["why"]) == (T + 200, "end_line")
    reviews = [(e["t"], e["phase"], e["reviewer"], e["round"], e["verdict"], e["findings"])
               for e in events if e["type"] == "review"]  # fmt: skip
    assert reviews[:2] == [
        (T + 20, "start", "neon-rev", 1, None, None),
        (T + 200, "end", "neon-rev", 1, "fix", 1),
    ]
    neon = [
        (e["t"], e["state"]) for e in events if e["type"] == "session" and e["name"] == "neon-rev"
    ]
    assert neon == [(T + 20, "working"), (T + 200, "idle")]
    assert summary["no_transcript_receivers"] == ["neon-rev"]


def test_a_prompt_naming_its_sender_is_a_send_ending_when_the_receiver_rests(world):
    events, _ = run(world)
    (send,) = [e for e in events if e["type"] == "send" and e["from"] == "lumbergh"]
    assert (send["to"], send["t"], send["text"]) == (
        "qua-1-alpha",
        T + 300,
        "please also check the docs",
    )
    (end,) = [e for e in events if e["type"] == "send_end" and e["id"] == send["id"]]
    assert (end["t"], end["why"]) == (T + 400, "receiver_idle")


def test_stages_follow_the_work(world):
    events, _ = run(world)
    stages = [(e["t"], e["stage"]) for e in events if e["type"] == "stage"]
    assert stages == [
        (T + 10, "building"),
        (T + 20, "review"),
        (T + 200, "fixing"),
        (T + 450, "ready"),  # the SHIP receipt for the committed tree
        (T + 500, "shipped"),  # the ship tag holds the branch's commit
    ]
    flags = [(e["t"], e["on"]) for e in events if e["type"] == "flag"]
    assert flags == [(T + 400, True)]
    assert any(
        e["type"] == "blurb" and e["text"] == "committed: feat: the alpha change" for e in events
    )


def test_the_window_cuts_and_the_snapshot_carries_open_work(world):
    # Cut mid-review: the open send and the review stage are in the snapshot.
    events, _ = run(world, since=T + 100, until=T + 220)
    snap = events[0]
    assert [s["to"] for s in snap["sends"]] == ["neon-rev"]
    assert snap["items"][0]["stage"] == "review"
    assert min(e["t"] for e in events[1:]) >= T + 100
    assert max(e["t"] for e in events) <= T + 220


def test_comms_from_the_server_fill_in_sends_no_transcript_showed(world, monkeypatch):
    monkeypatch.setattr(
        wb, "fetch_comms", lambda _s: [{"from": "lumbergh", "to": "neon-rev", "at": T + 550}]
    )
    events, summary = wb.backfill(T + 5, T + 600, config_dir=world["config"], claude_dir=world["claude"],
                                  server="http://x")  # fmt: skip
    sends = [e for e in events if e["type"] == "send" and e["t"] == T + 550]
    assert [(s["from"], s["to"]) for s in sends] == [("lumbergh", "neon-rev")]
    assert summary["comms_from_server"] == 1
    assert any("end unknown" in g for g in summary["guessed"])


def _log_reviews(world, *rows):
    """Lines as review._log writes them: (finished, state, the review's text, finding ids)."""
    from lumbergh import review

    lines = [
        {"at": iso(at), "session": "qua-1-alpha", "repo": "prod", "reviewer": "claude",
         "state": state, "range": "aaaaaaaaaaaa..bbbbbbbbbbbb", "files": 1, "duration_s": 20.0,
         "cost_usd": 0.1, "path": "/r.md", "error": None, "accepted": None, "checks": [],
         "left_behind": [], "finding_ids": ids, **review.summarize(text)}
        for at, state, text, ids in rows
    ]  # fmt: skip
    lines.append({"at": iso(T + 590), "event": "answered", "session": "qua-1-alpha"})
    log = world["config"] / "reviews" / "log.jsonl"
    log.write_text("".join(json.dumps(x) + "\n" for x in lines))


def test_logged_reviews_keep_their_verdict_findings_and_round(world):
    """ship review 3: every logged review replayed as "fix", round 1, with a dict of counts
    where the live feed has a number."""
    _log_reviews(
        world,
        (T + 540, "ready", "## Verdict\nFix first\n\n1. BLOCKER: a\n2. NIT: b\n", ["R1", "R2"]),
        (T + 550, "error", "", []),
        (T + 580, "ready", "## Verdict\nShip\n", []),
    )
    events, summary = run(world)
    got = [
        (e["t"], e["phase"], e["round"], e["verdict"], e["findings"])
        for e in events
        if e["type"] == "review" and e["reviewer"] == "claude"
    ]
    # neon's review of the same item was round 1.
    assert got == [
        (T + 520, "start", 2, None, None),
        (T + 540, "end", 2, "fix", 2),
        (T + 560, "start", 3, None, None),
        (T + 580, "end", 3, "ship", 0),
    ]
    assert sum("counted from its reviews" in g for g in summary["guessed"]) == 2
    assert wb.fold(events[1:])["items"][0]["rounds"] == 3


def test_a_review_that_overlaps_another_keeps_its_own_round(world):
    _log_reviews(world, (T + 100, "ready", "## Verdict\nShip\n", []))  # inside neon's
    events, _ = run(world)
    rounds = {}
    for e in events:
        if e["type"] == "review":
            rounds.setdefault(e["reviewer"], []).append((e["phase"], e["round"]))
    assert rounds["neon-rev"] == [("start", 1), ("end", 1)]
    assert rounds["claude"] == [("start", 2), ("end", 2)]


def test_sends_the_server_would_not_give_are_not_shown_as_none(world, monkeypatch):
    import httpx

    def summary():
        return wb.backfill(T + 5, T + 600, config_dir=world["config"], claude_dir=world["claude"],
                           server="http://x")[1]  # fmt: skip

    def down(*_a, **_kw):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "get", lambda *_a, **_kw: httpx.Response(401))
    assert summary()["comms_error"] == "the server answered 401"
    monkeypatch.setattr(httpx, "get", down)
    assert "no answer" in summary()["comms_error"]
    monkeypatch.setattr(httpx, "get", lambda *_a, **_kw: httpx.Response(200, json={"comms": []}))
    assert summary()["comms_error"] is None


def test_parsers():
    assert wb.send_in_command(
        'timeout 150 lb-send gemini-neon-reviewer "[qua-337 r2] Recheck"'
    ) == ("gemini-neon-reviewer", "[qua-337 r2] Recheck")
    assert wb.send_in_command("lb prompt --session tp-41 'go on' --wait") == ("tp-41", "go on")
    assert wb.send_in_command("lb state --session tp-41") is None
    assert wb.sender_in_prompt("From bill: next task") == "bill"
    assert wb.sender_in_prompt("[From remote-control] - hi") == "remote-control"
    assert wb.sender_in_prompt("Please do this") is None
    assert wb.parse_time("2026-12-31T12:00Z") == wb.parse_time("2026-12-31T06:00:00-06:00")
    assert "-var-home-u-projects-x" in wb.project_dir_names("/home/u/projects/x")


def test_only_real_runs_of_lb_ship_review_count():
    assert (
        wb.ship_review_target(
            "cd ~/projects/lumbergh && local/lb-ship-review work-board --base 6bd920e"
        )
        == "work-board"
    )
    assert (
        wb.ship_review_target("timeout 1700 local/lb-ship-review --base 6bd920e work-board > r.txt")
        == "work-board"
    )
    assert (
        wb.ship_review_target("lb-ship-review bundle/2026-12-31-3 --base 5c52df0")
        == "bundle/2026-12-31-3"
    )
    # Named in prose, a commit message or a patch: not a run.
    assert (
        wb.ship_review_target('git commit -m "x\neach branch runs\nlb-ship-review on itself"')
        is None
    )
    assert (
        wb.ship_review_target("echo 'Own ship review r3 (lb-ship-review --base 6bd920e): HOLD'")
        is None
    )


def test_a_curl_loop_to_the_prompt_api_sends_to_each_session_it_names():
    known = {"qua-337-upstream", "qua-342-model-label", "lumbergh", "gemini-neon-reviewer"}
    loop = (
        "for t in 337:qua-337-upstream 342:qua-342-model-label; do n=${t#*:}; "
        'curl -s -X POST http://localhost:8420/api/agent/sessions/$n/prompt -d "$(cat ~/.config/lumbergh/x)"; done'
    )
    assert sorted(r for r, _ in wb.receivers_in_command(loop, known)) == [
        "qua-337-upstream",
        "qua-342-model-label",
    ]
    # A path is no mention of the session "lumbergh"; a read of a pane is no send.
    assert (
        wb.receivers_in_command(
            "cat ~/.config/lumbergh/x; tmux capture-pane -t gemini-neon-reviewer", known
        )
        == []
    )
    assert wb.receivers_in_command("which lb-send lb-read lb-ship-review", known) == []


def test_a_reviewer_verdict_ignores_the_prompt_it_echoes():
    prompt = "[q r1] Reply with findings, each MUST FIX or NIT, then the line SHIP or DO NOT SHIP, then END q r1."
    reply = prompt + "\n1. a.py:3 NIT: naming\n2. b.py:9 MUST FIX: crash\nDO NOT SHIP\n"
    assert wb._verdict(reply, prompt) == ("fix", 1)
    assert wb._verdict(prompt + "\nNo findings.\n**SHIP**\n", prompt) == ("ship", 0)


@pytest.fixture
def central(monkeypatch):
    """The machine's zone set to US Central for the test, then put back."""
    import time

    monkeypatch.setenv("TZ", "America/Chicago")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("central")
def test_a_typed_time_with_no_offset_is_local_time():
    """--since 2026-12-31T06:00 means 6 AM where the person is, not 6 AM UTC."""
    assert wb.parse_cli_time("2026-12-31T06:00") == wb.parse_time("2026-12-31T12:00Z")
    assert wb.parse_cli_time("2026-12-31 06:00") == wb.parse_time("2026-12-31T12:00Z")
    # Z and explicit offsets mean what they say.
    assert wb.parse_cli_time("2026-12-31T06:00Z") == wb.parse_time("2026-12-31T06:00:00+00:00")
    assert wb.parse_cli_time("2026-12-31T06:00-06:00") == wb.parse_time("2026-12-31T12:00Z")
    assert wb.parse_cli_time("1800000000") == 1_800_000_000.0
    # Times read from data stay as they were: with no offset, UTC.
    assert wb.parse_time("2026-12-31T06:00") == wb.parse_time("2026-12-31T06:00Z")


@pytest.mark.usefixtures("central")
def test_the_run_says_which_zone_its_window_is_in():
    since = wb.parse_time("2026-12-31T12:00Z")
    until = wb.parse_time("2026-12-31T18:14Z")
    assert wb.describe_window(since, until) == "2026-12-31 12:00Z to 18:14Z (06:00 to 12:14 CST)"
    night = wb.describe_window(
        wb.parse_time("2026-12-30T23:00Z"), wb.parse_time("2026-12-31T09:00Z")
    )
    assert (
        night == "2026-12-30 23:00Z to 2026-12-31 09:00Z (2026-12-30 17:00 to 2026-12-31 03:00 CST)"
    )


@pytest.mark.usefixtures("central")
def test_lb_work_backfill_reads_local_times_and_prints_the_window(monkeypatch, capsys, tmp_path):
    from lumbergh.agent_cli import main as lb
    from lumbergh.agent_cli import work as work_cli

    seen = {}

    def fake(start, end, **_kw):
        seen["window"] = (start, end)
        return [{"v": 1, "t": start, "type": "snapshot", "items": [], "sessions": [], "sends": []}], {
            "events": 1, "counts": {"snapshot": 1}, "transcripts": [], "no_transcript_receivers": [],
            "comms_from_server": 0, "comms_error": "the server answered 401", "tags": [], "guessed": []}  # fmt: skip

    monkeypatch.setattr(wb, "backfill", fake)
    monkeypatch.setattr(work_cli, "BASE", "http://127.0.0.1:9")
    out = tmp_path / "day.jsonl"
    code = lb.main(
        [
            "work",
            "backfill",
            "--since",
            "2026-12-31T06:00",
            "--until",
            "2026-12-31T12:14",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    assert seen["window"] == (
        wb.parse_time("2026-12-31T12:00Z"),
        wb.parse_time("2026-12-31T18:14Z"),
    )
    printed = capsys.readouterr().out
    assert 'window: "2026-12-31 12:00Z to 18:14Z (06:00 to 12:14 CST)"' in printed
    assert "not read: the server answered 401" in printed
