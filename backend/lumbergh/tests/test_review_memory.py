"""The loop reviewer resumes one conversation per change; everyone else starts fresh."""

import json
import subprocess
from pathlib import Path

import pytest

from lumbergh import review, review_answer, review_change, review_loop, review_memory, ship_review
from lumbergh.activity.claude_code import ClaudeCodeAdapter
from lumbergh.tests.test_review_change import Desk, commit, desk, git  # noqa: F401

OK = "## Verdict\n**fix first**\n\n## Findings\nR1. should - x\n"


class Claude:
    """Claude Code's side: a file per conversation, and the running total it reports."""

    def __init__(self, home: Path, real_run):
        self.home, self.real_run = home, real_run
        self.cmds: list = []
        self.prompts: list = []
        self.fail = False

    def run(self, cmd, **kw):
        if cmd[0] != "claude":
            return self.real_run(cmd, **kw)
        self.cmds.append(cmd)
        self.prompts.append(kw["input"])
        resume = "--resume" in cmd
        talk = cmd[cmd.index("--resume" if resume else "--session-id") + 1]
        path = self.home / "projects" / "-the-folder" / f"{talk}.jsonl"
        if resume and not path.is_file():
            err = f"No conversation found with session ID: {talk}\n"
            return subprocess.CompletedProcess(cmd, 1, "", err)
        for side in (path.parent / talk / "tool-results", self.home / "session-env" / talk):
            side.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write("turn\n")
        if self.fail:
            return subprocess.CompletedProcess(cmd, 1, "boom", "")
        total = 0.4 * len(path.read_text().splitlines())
        return subprocess.CompletedProcess(
            cmd, 0, json.dumps({"result": OK, "total_cost_usd": total}), ""
        )

    def left(self):
        return sorted(p.name for p in self.home.rglob("*") if p.is_file() or "-" in p.name[1:])


@pytest.fixture
def claude(desk, tmp_path, monkeypatch):  # noqa: F811
    home = tmp_path / "claude"
    own = home / "projects" / "-the-folder" / "the-sessions-own.jsonl"
    own.parent.mkdir(parents=True)
    own.write_text("mine\n")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    monkeypatch.setattr(review_memory, "CONFIG_DIR", tmp_path / "cfg")
    c = Claude(home, subprocess.run)
    monkeypatch.setattr(review.subprocess, "run", c.run)
    commit(desk.wt, "work")
    return c


def one(desk, reviewer="claude"):  # noqa: F811
    wt = str(desk.wt)
    return review_memory.Remembered(wt, reviewer).run(
        lambda talk: review.run_reviewer(reviewer, wt, "REQUEST", talk)
    )


def talk_of(cmd):
    return next(cmd[cmd.index(f) + 1] for f in ("--resume", "--session-id") if f in cmd)


def test_later_rounds_resume_the_first_with_the_same_locked_command(desk, claude):  # noqa: F811
    costs = [one(desk)[1] for _ in range(3)]
    first, *later = claude.cmds
    assert "--session-id" in first
    assert all("--resume" in c and talk_of(c) == talk_of(first) for c in later)
    assert costs == pytest.approx([0.4, 0.4, 0.4])  # Claude reported 0.4, 0.8, 1.2

    def rest(cmd):
        cut = [a for a in cmd if a not in ("--resume", "--session-id", talk_of(cmd))]
        cut[cut.index("--max-budget-usd") + 1] = "any"
        return cut

    plain = review.claude_command("sonnet")
    plain.remove("--no-session-persistence")
    assert all(rest(c) == rest([*plain, "--resume", "x"]) for c in claude.cmds)
    assert "reviewed this change before" not in claude.prompts[0]
    assert "reviewed this change before" in claude.prompts[1]
    assert "REQUEST" in claude.prompts[1]


def test_between_rounds_it_is_not_in_the_sessions_history(desk, claude, monkeypatch):  # noqa: F811
    one(desk)
    assert claude.left() == ["-the-folder", "session-env", "the-sessions-own.jsonl"]
    kept = review_memory._kept(desk.change.reviewer["id"])
    assert kept.is_file()
    seen = []
    (claude.home / ".claude").symlink_to(claude.home)
    monkeypatch.setattr(Path, "home", lambda: claude.home)

    def during(talk):
        seen.append(ClaudeCodeAdapter.for_cwd(Path("/the/folder")).path.name)
        seen.append(len(list((claude.home / "projects" / "-the-folder").glob("*.jsonl"))))
        return review.run_reviewer("claude", str(desk.wt), "R", talk)

    review_memory.Remembered(str(desk.wt), "claude").run(during)
    assert seen == ["the-sessions-own.jsonl", 2]
    assert review.live_talks == {}


def test_a_lost_conversation_or_a_failed_review_starts_fresh(desk, claude):  # noqa: F811
    one(desk)
    first = desk.change.reviewer["id"]
    review_memory._kept(first).unlink()
    one(desk)
    assert "--session-id" in claude.cmds[-1]
    second = desk.change.reviewer["id"]
    assert second != first
    claude.fail = True
    with pytest.raises(review.ReviewError, match="boom"):
        one(desk)
    assert desk.change.reviewer is None
    assert not review_memory._kept(second).exists()
    assert claude.left() == ["-the-folder", "session-env", "the-sessions-own.jsonl"]


def test_one_claude_code_no_longer_knows_is_reviewed_fresh_in_the_same_round(
    desk, claude, monkeypatch  # noqa: F811
):  # fmt: skip
    one(desk)
    real = claude.run

    def forgets(cmd, **kw):
        if "--resume" in cmd:
            claude.cmds.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "No conversation found with session ID")
        return real(cmd, **kw)

    monkeypatch.setattr(review.subprocess, "run", forgets)
    assert one(desk)[0] == OK.strip()
    assert ["--resume" in c for c in claude.cmds] == [False, True, False]


@pytest.mark.usefixtures("claude")
def test_it_is_dropped_when_the_change_is_stopped_or_lands(desk):  # noqa: F811
    def remembers():
        one(desk)
        return review_memory._kept(desk.change.reviewer["id"])

    wt = str(desk.wt)
    kept = remembers()
    loop = review_loop.Loop("a", wt, "a", 1, 2.0, state="done", reason="cost limit")
    loop.change = review_change.key_of(wt)
    review_loop._loops["a"] = loop
    review_answer.answer("a", "stop", None, "Billy", "card")
    assert (desk.change.reviewer, kept.exists()) == (None, False)

    kept = remembers()
    by_hand = review_loop.Loop("a", wt, "a", 1, 2.0, stop_requested=True, change=loop.change)
    review_loop.drive(by_hand, desk.world, review.Scope())
    assert (desk.change.reviewer, kept.exists()) == (None, False)

    kept = remembers()
    git(desk.repo, "merge", "-q", "--ff-only", "x")
    assert (desk.change.reviewer, kept.exists()) == (None, False)


def test_one_cut_off_by_a_restart_is_cleared_at_the_next_start(desk, claude):  # noqa: F811
    one(desk)
    review_memory._begin(str(desk.wt), "claude")  # a round was running
    review_memory.sweep()
    assert desk.change.reviewer is None
    assert claude.left() == ["-the-folder", "session-env", "the-sessions-own.jsonl"]


@pytest.mark.usefixtures("claude")
def test_a_loop_asks_for_memory_and_no_other_review_does(desk, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(review, "start", lambda *_a, **kw: asked.append(kw["memory"]))
    review_loop.LivePorts(None).start_review("a", str(desk.wt), None, review.Scope())
    assert isinstance(asked[0], review_memory.Remembered)
    plain = review.claude_command("sonnet")
    assert "--no-session-persistence" in plain
    assert not {"--resume", "--session-id", "--continue"} & set(plain)
    # The final reviewer, even where the change has a conversation.
    one(desk)
    seen = []
    monkeypatch.setattr(
        ship_review.subprocess,
        "run",
        lambda cmd, **_kw: (
            seen.append(cmd)
            or subprocess.CompletedProcess(cmd, 0, json.dumps({"result": "SHIP"}), "")
        ),
    )
    ship_review._run_reviewer("p", desk.wt, "opus")
    assert "--no-session-persistence" in seen[0]
    assert not {"--resume", "--session-id", "--continue"} & set(seen[0])


def test_the_repos_model_is_used_and_another_one_starts_a_conversation(desk, claude):  # noqa: F811
    def round_on(model):
        memory = review_memory.Remembered(str(desk.wt), "claude", model)
        job = review.Job("running", "claude", "now", model=model)
        review._ask_reviewer(job, str(desk.wt), "R", memory)
        cmd = claude.cmds[-1]
        return cmd[cmd.index("--model") + 1], "--resume" in cmd

    assert [round_on(m) for m in (None, "opus", "opus", "haiku")] == [
        ("sonnet", False), ("opus", False), ("opus", True), ("haiku", False),
    ]  # fmt: skip


def test_a_failed_run_says_what_it_used(desk, claude, monkeypatch):  # noqa: F811
    out = json.dumps({"is_error": True, "result": "over budget", "total_cost_usd": 1.2})
    failed = subprocess.CompletedProcess([], 1, out, "")
    real = claude.run
    monkeypatch.setattr(
        review.subprocess,
        "run",
        lambda cmd, **kw: failed if cmd[0] == "claude" else real(cmd, **kw),
    )
    with pytest.raises(review.ReviewError) as e:
        one(desk)
    assert e.value.cost == 1.2


def test_a_conversation_that_cant_be_kept_costs_only_the_memory(desk, claude, monkeypatch):  # noqa: F811
    def full(*_a):
        raise OSError("disk full")

    monkeypatch.setattr(review_memory.shutil, "move", full)
    assert one(desk)[:2] == (OK.strip(), 0.4)
    assert claude.left() == ["-the-folder", "session-env", "the-sessions-own.jsonl"]
    one(desk)
    assert "--session-id" in claude.cmds[-1]


@pytest.mark.parametrize("fails", [False, True])
def test_a_session_may_start_again_when_the_review_ends_however_it_ends(desk, claude, fails):  # noqa: F811
    wt = str(desk.wt)
    allowed = []

    def during(talk):
        allowed.append(review_memory.may_launch(wt))
        return review.run_reviewer("claude", wt, "R", talk)

    claude.fail = fails
    try:
        review_memory.Remembered(wt, "claude").run(during)
    except review.ReviewError:
        assert fails
    assert allowed == [False]
    assert review_memory.may_launch(wt)
    review_memory._launching.clear()


def test_a_git_error_while_forgetting_never_hides_the_reviews_own(desk, claude, monkeypatch):  # noqa: F811
    out = json.dumps({"is_error": True, "result": "over budget", "total_cost_usd": 1.2})
    failed = subprocess.CompletedProcess([], 1, out, "")

    def broken(*_a):
        raise review.ReviewError("git branch failed")

    def run(cmd, **kw):
        if cmd[0] != "claude":
            return claude.run(cmd, **kw)
        monkeypatch.setattr(review_change, "_identity", broken)  # from here on
        return failed

    monkeypatch.setattr(review.subprocess, "run", run)
    with pytest.raises(review.ReviewError, match="over budget") as e:
        one(desk)
    assert e.value.cost == 1.2
