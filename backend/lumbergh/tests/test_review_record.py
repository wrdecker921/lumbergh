"""One durable record per change: its reviews, their findings' outcomes, Billy's answers, the
ship; and `lb review stats`, the ship's one line, and the backfill from older logs."""

# ruff: noqa: F811 (the fixtures are imported from the review tests)

import json
import os
import time
from pathlib import Path

import pytest

from lumbergh import (
    review,
    review_answer,
    review_change,
    review_events,
    review_loop,
    review_record,
    review_record_backfill,
    ship_review,
)
from lumbergh.agent_cli import main as lb
from lumbergh.tests.test_review_change import commit, desk, git  # noqa: F401
from lumbergh.tests.test_review_events import BAD, FIX, GOOD, SHIP, TOLD, claude, final  # noqa: F401


def records():
    return review_record.every()


def only():
    (rec,) = records()
    return rec


def test_a_loop_keeps_every_round_and_what_became_of_each_finding(desk, claude):
    claude.replies = [FIX, SHIP]
    desk.queued()
    rec = only()
    assert (rec["repo"], rec["branch"], rec["closed"]) == ("repo", "x", None)
    one, two = rec["reviews"]
    assert rec["ready_at"] == one["started_at"]
    assert [r["kind"] for r in (one, two)] == ["loop", "loop"]
    assert [r["round"] for r in (one, two)] == [1, 2]
    assert (one["verdict"], one["must_fix"], one["nits"]) == ("FINDINGS", 2, 1)
    assert (one["cost_usd"], one["tokens_in"], one["tokens_out"]) == (
        0.4,
        TOLD["input"],
        TOLD["output"],
    )
    assert one["ended_at"]
    assert one["duration_s"] is not None
    assert one["head"]
    fixed = review_loop.get("a").rounds[0]["head_after"]
    assert one["findings"] == [
        {"id": "R1", "severity": "blocker", "outcome": "fixed", "commit": fixed[:12]},
        {"id": "R2", "severity": "verify", "outcome": None, "commit": None},
        {"id": "R3", "severity": "nit", "outcome": None, "commit": None},
    ]
    assert (two["verdict"], two["findings"]) == ("CLEAN", [])
    assert rec["totals"]["reviews"] == 2
    assert rec["totals"]["cost_usd"] == pytest.approx(0.8)


def test_a_record_says_nothing_a_review_said_and_names_no_file(desk, claude):
    claude.replies = [FIX, SHIP]
    desk.queued()
    text = "".join(p.read_text() for p in review_record.records_dir().glob("*.json"))
    for said in ("secret_plan", "drops the last row", "typo", "may be slow", str(desk.wt)):
        assert said not in text


@pytest.mark.parametrize(
    ("evidence", "commit_named"), [("fixed in 1a2b3c4d", "1a2b3c4d"), ("fixed", None)]
)
def test_the_fixing_commit_is_the_one_the_answer_names(evidence, commit_named):
    entry = {
        "run_id": "r",
        "head": "aaa",
        "head_after": "bbbbbbbbbbbbbbbb",
        "findings": [{"id": "R1", "severity": "should"}, {"id": "R2", "severity": "nit"},
                     {"id": "R3", "severity": "nit"}, {"id": "R4", "severity": "nit"}],
        "answers": [{"id": "R1", "verdict": "confirmed", "evidence": evidence},
                    {"id": "R2", "verdict": "wrong"}, {"id": "R3", "verdict": "unsure"},
                    {"id": "R4", "verdict": "wrong"}],
        "outcomes": {"R4": {"state": "withdrawn"}},
    }  # fmt: skip
    got = review_record.loop_findings(entry)
    assert [(f["outcome"], f["commit"]) for f in got] == [
        ("fixed", commit_named or "bbbbbbbbbbbb"), ("rejected", None), ("deferred", None),
        ("rejected", None),
    ]  # fmt: skip
    entry["head_after"] = "aaa"  # confirmed but nothing committed
    assert review_record.loop_findings(entry)[0]["outcome"] == "deferred"


def test_a_final_review_is_on_the_record_with_its_cost_in_the_receipt_too(desk, final):
    final.replies = [BAD]
    assert ship_review.review("main", "x")[0] == "HOLD"
    review = only()["reviews"][0]
    assert (review["kind"], review["model"], review["verdict"]) == ("final", "opus", "HOLD")
    assert (review["must_fix"], review["nits"], review["cost_usd"]) == (2, 1, 0.4)
    assert review["head"] == git(desk.wt, "rev-parse", "x")
    assert [(f["id"], f["severity"]) for f in review["findings"]] == [
        ("1", "must_fix"), ("2", "must_fix"), ("3", "nit")
    ]  # fmt: skip
    lines = (Path(os.environ["LUMBERGH_SHIP_REVIEWS"]) / ship_review.tree_of("x")).read_text()
    assert lines.splitlines()[:4] == [
        "HOLD", f"base={git(desk.wt, 'rev-parse', 'main')}", "reviewer=claude opus", "cost_usd=0.4"
    ]  # fmt: skip


def test_end_events_carry_the_whole_changes_cost_final_reviews_included(desk, final):
    final.replies = [GOOD, BAD, SHIP]
    ship_review.review("main", "x")
    ship_review.review("main", "x")
    ends = [r["end"] for r in review_events.runs().values()]
    assert [(e["cost_usd"], e["change_cost_usd"], e["change_rounds"]) for e in ends] == [
        (0.4, 0.4, 0), (0.4, 0.8, 0)
    ]  # fmt: skip
    desk.queued()  # a loop round after them counts them too, and is its first round
    end = list(review_events.runs().values())[-1]["end"]
    assert (end["change_cost_usd"], end["change_rounds"]) == (pytest.approx(1.2), 1)
    assert only()["totals"]["cost_usd"] == pytest.approx(1.2)


def test_the_reviewers_replies_count_in_the_changes_cost():
    rec = review_record.new("k", "r", "b")
    rec["reviews"] = [review_record.new_review("loop", cost_usd=0.4, reply_cost_usd=0.1)]
    assert review_record.totals(rec)["cost_usd"] == pytest.approx(0.5)


def test_a_final_review_that_could_not_say_its_cost_says_so():
    assert ship_review._cost_line(None) == "?"
    assert ship_review._cost_line(1.2700001) == "1.27"


def test_a_session_records_what_became_of_a_final_reviews_findings(
    desk, final, monkeypatch, capsys
):
    final.replies = [BAD]
    ship_review.review("main", "x")
    monkeypatch.chdir(desk.wt)
    fix = commit(desk.wt, "fix-one")
    assert lb.main(["review", "outcome", "1", "fixed"]) == 0
    assert lb.main(["review", "outcome", "2", "rejected"]) == 0
    assert lb.main(["review", "outcome", "3", "deferred", "--commit", "HEAD"]) == 0
    assert lb.main(["review", "outcome", "4", "fixed"]) == 1
    assert lb.main(["review", "outcome", "1", "done"]) == 1
    assert lb.main(["review", "outcome", "1", "fixed", "--commit", "nope"]) == 1
    capsys.readouterr()
    found = only()["reviews"][0]["findings"]
    assert [(f["outcome"], f["commit"]) for f in found] == [
        ("fixed", fix[:12]), ("rejected", None), ("deferred", fix[:12])
    ]  # fmt: skip


def test_a_session_records_a_neon_round(desk, monkeypatch, capsys):
    monkeypatch.chdir(desk.wt)
    assert (
        lb.main(["review", "neon", "1", "DO-NOT-SHIP", "--must-fix", "2", "--seconds", "300"]) == 0
    )
    assert lb.main(["review", "neon", "2", "ship", "--nits", "1"]) == 0
    assert lb.main(["review", "neon", "3", "maybe"]) == 2
    assert lb.main(["review", "neon", "3", "SHIP", "--nits", "-1"]) == 2
    capsys.readouterr()
    rec = only()
    one, two = rec["reviews"]
    assert (one["kind"], one["verdict"], one["must_fix"], one["duration_s"]) == (
        "neon",
        "DO NOT SHIP",
        2,
        300,
    )
    assert (two["round"], two["verdict"], two["nits"]) == (2, "SHIP", 1)
    assert rec["ready_at"] == one["started_at"]
    assert rec["key"] == desk.change.key


def test_billys_answer_is_kept_with_how_long_it_waited(desk, claude):
    claude.replies = [FIX, FIX, FIX]
    desk.settings["rounds"] = 1
    desk.queued()
    loop = review_loop.get("a")
    assert review_loop.waits_for_billy(loop)
    review_answer.answer("a", "stop", "his words", "Billy", "card")
    (said,) = only()["answers"]
    assert said["answer"] == "stop"
    assert 0 <= said["waited_s"] < 30
    assert "his words" not in json.dumps(only())


def test_a_landed_change_keeps_its_record_and_the_next_gets_its_own(desk, claude):
    claude.replies = [SHIP, SHIP]
    desk.queued()
    git(desk.repo, "merge", "-q", "--ff-only", "x")
    desk.queued()
    old, new = records()
    assert (old["closed"], new["closed"]) == ("landed", None)
    assert len(old["reviews"]) == len(new["reviews"]) == 1
    assert list(review_record.records_dir().glob(f"{old['key']}-*.json"))


def test_a_renamed_branch_carries_its_record(desk, claude):
    claude.replies = [SHIP]
    desk.queued()
    git(desk.wt, "branch", "-m", "y")
    key = review_change.of(str(desk.wt)).key
    rec = only()
    assert (rec["key"], rec["branch"]) == (key, "y")


def test_nothing_that_goes_wrong_here_stops_a_review(desk, claude, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(review_record, "_locked", boom)
    claude.replies = [FIX, SHIP]
    desk.queued()
    assert review_loop.get("a").reason.startswith("reviewer says ship")
    assert [e["end"]["state"] for e in review_events.runs().values()] == ["done", "done"]


# -- the ship ----------------------------------------------------------------------


@pytest.mark.usefixtures("final")
def test_a_ship_closes_the_records_of_what_it_landed_and_says_one_line(desk, claude):
    claude.replies = [FIX, SHIP, GOOD]
    desk.queued()
    ship_review.review("main", "x")
    before, target = git(desk.repo, "rev-parse", "main"), git(desk.wt, "rev-parse", "x")
    git(desk.repo, "merge", "-q", "--ff-only", "x")
    line = review_record.shipped(str(desk.repo), before, target, "ship/2027-01-01-1", "x")
    rec = only()
    assert (rec["closed"], rec["ship_tag"]) == ("shipped", "ship/2027-01-01-1")
    assert (rec["files"], rec["lines_added"], rec["lines_removed"]) == (3, 3, 0)
    assert rec["first_commit_at"]
    assert rec["fix_commits"] == 1
    assert line.startswith("reviews 3 (loop 2, final 1), $1.20, ready to ship ")
    assert line.endswith(", 1 fix commit")


def test_a_change_is_found_in_a_ship_by_the_commit_it_was_reviewed_at(desk, claude):
    claude.replies = [SHIP]
    desk.queued()
    before = git(desk.repo, "rev-parse", "main")
    git(desk.repo, "merge", "-q", "--no-ff", "-m", "land", "x")
    review_record.shipped(str(desk.repo), before, git(desk.repo, "rev-parse", "main"), "t1")
    assert only()["ship_tag"] == "t1"


def test_a_ship_with_nothing_on_record_gets_one_from_its_receipt(tmp_path, desk):
    before = git(desk.repo, "rev-parse", "main")
    target = commit(desk.repo, "alone")
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    tree = git(desk.repo, "rev-parse", f"{target}^{{tree}}")
    (receipts / tree).write_text(f"SHIP\nbase={before}\nreviewer=claude opus\ncost_usd=1.5\n\n"
                                 "1. **NIT: a.py:1** a thing\n\nSHIP\n")  # fmt: skip
    line = review_record.shipped(str(desk.repo), before, target, "t2", None, receipts)
    rec = only()
    (review,) = rec["reviews"]
    assert (review["verdict"], review["nits"], review["cost_usd"], review["model"]) == (
        "SHIP",
        1,
        1.5,
        "opus",
    )
    assert "a thing" not in json.dumps(rec)
    assert line.startswith("reviews 1 (final 1), $1.50")


@pytest.mark.usefixtures("desk")
def test_the_cli_never_fails_louder_than_a_line(tmp_path, capsys):
    assert review_record.main(["ship", "--repo", str(tmp_path), "--from", "a", "--to", "b",
                               "--tag", "t"]) in (0, 1)  # fmt: skip
    assert capsys.readouterr().out.strip().startswith("reviews")


# -- stats -------------------------------------------------------------------------


def _rec(branch, ready, shipped, costs, answers=(), fixes=None):
    rec = review_record.new(f"k-{branch}", "repo", branch)
    rec["ready_at"], rec["shipped_at"] = review_record.iso(ready), review_record.iso(shipped)
    rec["ship_tag"] = "ship/x" if shipped else None
    rec["reviews"] = [review_record.new_review(k, cost_usd=c, must_fix=1, nits=2) for k, c in costs]
    rec["answers"] = [{"answer": "go", "at": None, "waited_s": w} for w in answers]
    rec["fix_commits"] = fixes
    return rec


@pytest.mark.usefixtures("desk")
def test_stats_prints_a_line_per_change_and_the_averages(capsys):
    now = time.time()
    review_record.records_dir().mkdir(parents=True)
    for rec in (
        _rec("one", now - 7200, now, [("loop", 0.5), ("final", 1.0)], [600], 2),
        _rec("two", now - 3600, None, [("neon", None)]),
    ):
        review_record._write(review_record.records_dir() / f"{rec['key']}.json", rec)
    assert lb.main(["review", "stats"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split()[:4] == ["change", "repo", "reviews", "L/F/N"]
    one = next(line for line in out if line.startswith("one"))
    assert one.split()[2:9] == ["2", "1/1/0", "2", "4", "$1.50", "2h00m", "10m"]
    two = next(line for line in out if line.startswith("two"))
    assert two.split()[-1] == "open"
    assert out[-1].split()[:4] == ["average", "of", "2", "1.5"]
    assert lb.main(["review", "stats", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert (got["averages"]["cost_usd"], len(got["changes"])) == (1.5, 2)


# -- backfill ----------------------------------------------------------------------


def _since():
    return time.time() - 86400


def _older(tmp_path):
    """A config folder with a ship, its receipt, its reviewer run, a neon diff, and a loop's
    reviews in the log, as the files look on the desktop."""
    conf = tmp_path / "conf"
    repo = tmp_path / "prod"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "my-local-changes")
    before = commit(repo, "base")
    git(repo, "checkout", "-q", "-b", "qua-9-thing")
    commit(repo, "one")
    target = commit(repo, "two")
    git(repo, "checkout", "-q", "my-local-changes")
    git(repo, "merge", "-q", "--ff-only", "qua-9-thing")
    now = time.time()
    (conf / "ship-reviews").mkdir(parents=True)
    tree = git(repo, "rev-parse", f"{target}^{{tree}}")
    receipt = conf / "ship-reviews" / tree
    receipt.write_text(f"SHIP\nbase={before}\nreviewer=claude opus\n\n**MUST FIX** x.py:1 hidden\n"
                       "1. MUST FIX: secret words\n\nSHIP\n")  # fmt: skip
    os.utime(receipt, (now - 600, now - 600))
    (conf / "reviews" / "runs").mkdir(parents=True)
    run = {"run_id": "r1", "at": now - 700, "start": {"reviewer": "final", "model": "opus",
           "branch": "qua-9-thing"}, "end": {"duration_s": 100, "cost_usd": 1.25, "tokens_in": 9,
           "tokens_out": 3, "state": "done"}}  # fmt: skip
    (conf / "reviews" / "runs" / "r1.json").write_text(json.dumps(run))
    (conf / "ship-log.jsonl").write_text(
        json.dumps({"at": now - 60, "state": "stopped", "from": before, "to": target}) + "\n"
        + json.dumps({"at": now, "state": "shipped", "from": before, "to": target,
                      "tag": "ship/2027-01-01-1"}) + "\n"
    )  # fmt: skip
    neon = tmp_path / "neon"
    neon.mkdir()
    for n, age in ((1, 3000), (2, 2000)):
        (neon / f"qua-9-r{n}.diff").write_text("diff")
        os.utime(neon / f"qua-9-r{n}.diff", (now - age, now - age))
    (neon / "other-r1.diff").write_text("diff")
    md = tmp_path / "rev.md"
    md.write_text("## Verdict\n**fix first**\n\n## Findings\nR1. **should** - f.py:1 - bad\n")
    log = [
        {"at": review_record.iso(now - 900), "session": "s", "repo": "kr", "state": "ready",
         "range": "aaa..bbb", "duration_s": 100, "cost_usd": 0.5, "path": str(md),
         "finding_ids": ["R1"], "verdict": "fix first",
         "findings": {"blocker": 0, "should": 1, "verify": 0, "nit": 0}},
        {"at": review_record.iso(now - 800), "event": "answered", "path": str(md),
         "answers": [{"id": "R1", "verdict": "confirmed", "evidence": "bad, fixed in 2ec79a6"}]},
        {"at": review_record.iso(now - 700), "session": "s", "repo": "kr", "state": "ready",
         "range": "aaa..ccc", "duration_s": 50, "cost_usd": 0.25, "path": str(tmp_path / "x.md"),
         "finding_ids": [], "verdict": "ship",
         "findings": {"blocker": 0, "should": 0, "verify": 0, "nit": 0}},
    ]  # fmt: skip
    (conf / "reviews" / "log.jsonl").write_text("".join(json.dumps(e) + "\n" for e in log))
    return conf, repo, neon, before, target


def test_backfill_rebuilds_older_changes_from_the_logs(tmp_path):
    conf, repo, neon, _before, target = _older(tmp_path)
    shipped, logged = review_record_backfill.backfill(_since(), conf, str(repo), neon)
    assert (shipped["branch"], shipped["ticket"], shipped["ship_tag"]) == (
        "qua-9-thing",
        "QUA-9",
        "ship/2027-01-01-1",
    )
    assert (shipped["files"], shipped["lines_added"], shipped["backfilled"]) == (2, 2, True)
    kinds = [(r["kind"], r["round"]) for r in shipped["reviews"]]
    assert kinds == [("neon", 1), ("neon", 2), ("final", None)]
    final_one = shipped["reviews"][-1]
    assert (final_one["cost_usd"], final_one["run_id"], final_one["must_fix"]) == (1.25, "r1", 2)
    assert final_one["head"] == target[:12]
    assert shipped["ready_at"] == shipped["reviews"][0]["started_at"]
    assert shipped["totals"]["ready_to_ship_s"] == pytest.approx(3000, abs=2)
    assert (logged["session"], len(logged["reviews"])) == ("s", 2)
    one = logged["reviews"][0]
    assert (one["kind"], one["must_fix"], one["cost_usd"]) == ("single", 1, 0.5)
    assert one["findings"] == [
        {"id": "R1", "severity": "should", "outcome": "fixed", "commit": "2ec79a6"}
    ]
    text = json.dumps([shipped, logged])
    for said in ("secret words", "hidden", "bad", "f.py", "x.py", str(tmp_path)):
        assert said not in text


@pytest.mark.usefixtures("desk")
def test_backfill_writes_only_its_file_and_never_over_a_record(tmp_path, capsys, monkeypatch):
    conf, repo, neon, *_ = _older(tmp_path)
    monkeypatch.setattr(review_record_backfill, "default_neon_dir", lambda: neon)
    monkeypatch.setattr(review_record, "CONFIG_DIR", conf)
    monkeypatch.setattr("lumbergh.constants.CONFIG_DIR", conf)
    monkeypatch.setattr("lumbergh.review_repos.repo_of", lambda _w: str(repo))
    before = {p: p.stat().st_mtime for p in conf.rglob("*") if p.is_file()}
    out = tmp_path / "out" / "backfill.jsonl"
    since = review_record.iso(_since())
    assert lb.main(["review", "backfill", "--since", since, "--out", str(out)]) == 0
    assert not review_record.records_dir().exists()
    assert {p: p.stat().st_mtime for p in conf.rglob("*") if p.is_file()} == before
    assert len(out.read_text().splitlines()) == 2
    assert lb.main(["review", "stats", "--from", str(out)]) == 0
    assert "qua-9-thing" in capsys.readouterr().out
    records_then = review_record_backfill.backfill(_since(), conf, str(repo), neon)
    assert review_record_backfill.save_new(records_then) == (2, 0)
    saved = {p: p.read_text() for p in review_record.records_dir().glob("*.json")}
    records_then[0]["ship_tag"] = "changed"
    assert review_record_backfill.save_new(records_then) == (0, 2)
    assert {p: p.read_text() for p in review_record.records_dir().glob("*.json")} == saved


def test_final_findings_are_counted_in_order():
    text = "**MUST FIX**\n\n1. a\n2. b\n\n**NIT**\n\n3. c\n\n4. **MUST FIX: d**\n\nDO NOT SHIP"
    assert review_events.labels(text) == ["M", "M", "N", "M"]
    assert review_events.count_labels(text) == (3, 1)
    assert review_events.count_labels(BAD) == (2, 1)


# -- neon r1 ------------------------------------------------------------------------


def test_a_change_the_ships_restart_saw_land_is_still_shipped_by_it(desk, claude):
    """lb-ship's restart sweeps the changes and closes this one as landed before lb-ship
    says it shipped it: the ship still finds it, and there is no second record."""
    claude.replies = [SHIP]
    desk.queued()
    before, target = git(desk.repo, "rev-parse", "main"), git(desk.wt, "rev-parse", "x")
    git(desk.repo, "merge", "-q", "--ff-only", "x")
    review_change.sweep()
    assert only()["closed"] == "landed"
    line = review_record.shipped(str(desk.repo), before, target, "t3", "x")
    rec = only()
    assert (rec["closed"], rec["ship_tag"], len(rec["reviews"])) == ("shipped", "t3", 1)
    assert line.startswith("reviews 1 (loop 1)")


def test_a_change_that_landed_long_ago_is_not_taken_by_a_later_ship(desk, claude, monkeypatch):
    claude.replies = [SHIP]
    desk.queued()
    before = git(desk.repo, "rev-parse", "main")
    git(desk.repo, "merge", "-q", "--ff-only", "x")
    review_change.sweep()
    later = time.time() + review_record.LANDED_GRACE + 60
    monkeypatch.setattr(review_record.time, "time", lambda: later)
    review_record.shipped(str(desk.repo), before, git(desk.repo, "rev-parse", "main"), "t4", "x")
    landed, fresh = sorted(records(), key=lambda r: r["closed"])
    assert (landed["closed"], landed["ship_tag"]) == ("landed", None)
    assert fresh["ship_tag"] == "t4"


def test_starting_a_loop_by_hand_over_one_that_waits_is_a_go_on_the_record(
    desk, claude, monkeypatch
):
    from lumbergh.routers import review as review_router

    monkeypatch.setattr(review_router, "get_session_workdir", lambda _n: desk.wt)
    claude.replies = [FIX, SHIP]
    desk.settings["rounds"] = 1
    desk.queued()
    review_router.start_loop("a", review_router.LoopBody(run_checks=False))
    (said,) = only()["answers"]
    assert said["answer"] == "go"
    assert 0 <= said["waited_s"] < 30


@pytest.mark.usefixtures("desk")
def test_backfill_saves_no_second_record_of_a_ship_already_on_record(tmp_path):
    rec = _rec("live", time.time() - 60, time.time(), [("final", 1.0)])
    rec["ship_tag"] = "ship/2027-01-01-1"
    review_record.records_dir().mkdir(parents=True, exist_ok=True)
    review_record._write(review_record.records_dir() / "live-1.json", rec, exclusive=True)
    conf, repo, neon, *_ = _older(tmp_path)
    found = review_record_backfill.backfill(_since(), conf, str(repo), neon)
    assert review_record_backfill.save_new(found) == (1, 1)
    assert sorted(r.get("ship_tag") or "-" for r in records()) == ["-", "ship/2027-01-01-1"]
    with pytest.raises(FileExistsError):
        review_record._write(review_record.records_dir() / "live-1.json", rec, exclusive=True)
    assert not list(review_record.records_dir().glob("*.tmp"))


@pytest.mark.parametrize(
    ("diff", "branch", "ticket", "named"),
    [
        ("qua-3-r1", None, "QUA-3", True),
        ("qua-34", None, "QUA-3", False),
        ("qua-346-r2", None, "QUA-3", False),
        ("merged-pushes", "feature/merged-pushes", None, True),
        ("loop-nits", "review-loop-nits", None, True),
        ("update-notice-hint", "update-notice", None, True),
        ("nits", "review-loopnits", None, False),
        ("update-noticeboard", "update-notice", None, False),
    ],
)
def test_a_neon_diff_is_named_after_its_branch_or_ticket_at_a_boundary(diff, branch, ticket, named):
    assert review_record_backfill._named_after(diff, branch, ticket) is named


def test_the_ship_line_counts_the_reviewers_replies():
    rec = _rec("one", time.time() - 60, time.time(), [("loop", 0.4)])
    rec["reviews"][0]["reply_cost_usd"] = 0.1
    assert "$0.50" in review_record._one_line([rec])


# -- ship review r1 -------------------------------------------------------------------


def _log_at(conf, head, at=None):
    entry = {"at": review_record.iso(at or time.time() - 650), "session": "b", "repo": "prod",
             "state": "ready", "range": f"aaa..{head[:12]}", "duration_s": 30, "cost_usd": 0.3,
             "finding_ids": [], "verdict": "ship",
             "findings": {"blocker": 0, "should": 0, "verify": 0, "nit": 0}}  # fmt: skip
    with (conf / "reviews" / "log.jsonl").open("a") as fh:
        fh.write(json.dumps(entry) + "\n")


@pytest.mark.usefixtures("desk")
def test_backfill_puts_a_loops_logged_reviews_in_its_ships_record(tmp_path):
    conf, repo, neon, _before, target = _older(tmp_path)
    _log_at(conf, target)
    found = review_record_backfill.backfill(_since(), conf, str(repo), neon)
    shipped = next(r for r in found if r.get("ship_tag"))
    assert len(found) == 2  # the ship, and the other repo's loop; not a third
    assert [r["kind"] for r in shipped["reviews"]].count("single") == 1
    assert shipped["totals"]["cost_usd"] == pytest.approx(1.55)
    assert not any(k.startswith("_") for r in found for k in r)


@pytest.mark.usefixtures("desk")
def test_backfill_leaves_out_reviews_already_on_a_live_record(tmp_path):
    conf, repo, neon, *_ = _older(tmp_path)
    live = _rec("kr", time.time() - 900, None, [("loop", 0.5)])
    live["reviews"][0]["head"] = "bbb"
    review_record.records_dir().mkdir(parents=True, exist_ok=True)
    review_record._write(review_record.records_dir() / "kr.json", live)
    found = review_record_backfill.backfill(_since(), conf, str(repo), neon)
    (logged,) = [r for r in found if not r.get("ship_tag")]
    assert [r["head"] for r in logged["reviews"]] == ["ccc"]


def test_a_ship_never_takes_a_backfilled_record(desk, claude):
    claude.replies = [SHIP]
    desk.queued()
    rec = only()
    path = review_record.records_dir() / f"{rec['key']}.json"
    rec["backfilled"] = True
    review_record._write(path, rec)
    before = git(desk.repo, "rev-parse", "main")
    git(desk.repo, "merge", "-q", "--ff-only", "x")
    review_record.shipped(str(desk.repo), before, git(desk.repo, "rev-parse", "main"), "t5", "x")
    assert json.loads(path.read_text())["ship_tag"] is None  # kept, and as it was
    assert sorted(r.get("ship_tag") or "-" for r in records()) == ["-", "t5"]


def test_a_squashed_pr_is_found_by_the_tree_it_was_reviewed_at(desk, final):
    final.replies = [GOOD]
    ship_review.review("main", "x")
    before = git(desk.repo, "rev-parse", "main")
    git(desk.repo, "merge", "-q", "--squash", "x")
    git(desk.repo, "commit", "-q", "-m", "squashed")
    target = git(desk.repo, "rev-parse", "main")
    review_record.shipped(str(desk.repo), before, target, "t6")  # --fork-tip: no branch
    rec = only()
    assert (rec["closed"], rec["ship_tag"], rec["branch"]) == ("shipped", "t6", "x")


def test_the_feeds_change_cost_never_drops_below_the_budgets(desk, claude):
    claude.replies = [SHIP, SHIP]
    desk.queued()
    with review_change.edit(str(desk.wt)) as change:
        change.cost += 5.0  # spent before the record began
        change.cap = 20.0
    desk.queued()
    end = list(review_events.runs().values())[-1]["end"]
    assert end["change_cost_usd"] == pytest.approx(5.8)


# -- changes that only final or neon reviews saw ---------------------------------------


def only_final(final):
    """A final review of x, which no loop (and so no budget) ever saw."""
    final.replies = [GOOD]
    ship_review.review("main", "x")
    assert review_change.every() == []


def only_neon(desk, monkeypatch):
    if not (desk.wt / "work").exists():
        commit(desk.wt, "work")
    monkeypatch.chdir(desk.wt)
    assert lb.main(["review", "neon", "1", "SHIP"]) == 0
    assert review_change.every() == []


@pytest.fixture(params=["final", "neon"])
def unbudgeted(request, desk, monkeypatch):
    if request.param == "final":
        only_final(request.getfixturevalue("final"))
    else:
        only_neon(desk, monkeypatch)
    return desk


def test_one_with_no_loop_closes_when_its_branch_is_deleted(unbudgeted):
    desk = unbudgeted
    review_change.sweep()
    assert only()["closed"] is None  # still there
    git(desk.repo, "worktree", "remove", "--force", str(desk.wt))
    review_change.sweep()
    assert only()["closed"] is None  # the branch is
    git(desk.repo, "branch", "-D", "x")
    review_change.sweep()
    rec = only()
    assert (rec["closed"], rec["branch"], len(rec["reviews"])) == ("deleted", "x", 1)
    (path,) = review_record.records_dir().glob("*.json")
    assert str(desk.repo) not in path.read_text()


@pytest.mark.parametrize("how", ["ff", "squash"])
def test_one_with_no_loop_closes_when_it_landed_another_way(unbudgeted, how):
    desk = unbudgeted
    if how == "ff":
        git(desk.repo, "merge", "-q", "--ff-only", "x")
    else:
        commit(desk.repo, "meanwhile")
        git(desk.repo, "merge", "-q", "--squash", "x")
        git(desk.repo, "commit", "-q", "-m", "squashed")
    review_change.sweep()
    assert only()["closed"] == "landed"


def test_one_with_no_loop_follows_a_renamed_branch_and_then_closes(unbudgeted):
    desk = unbudgeted
    git(desk.wt, "branch", "-m", "y")
    git(desk.wt, "commit", "-q", "--amend", "-m", "said better")
    review_change.sweep()
    rec = only()
    assert (rec["closed"], rec["branch"]) == (None, "y")
    assert rec["key"] == desk.change.key
    git(desk.repo, "worktree", "remove", "--force", str(desk.wt))
    git(desk.repo, "branch", "-D", "y")
    review_change.sweep()
    assert only()["closed"] == "deleted"


def test_a_neon_round_on_uncommitted_work_is_no_landing(desk, monkeypatch):
    monkeypatch.chdir(desk.wt)  # at main's own commit
    assert lb.main(["review", "neon", "1", "SHIP"]) == 0
    review_change.sweep()
    assert only()["closed"] is None


def test_one_with_no_loop_stays_when_git_cant_tell(unbudgeted, monkeypatch):
    git(unbudgeted.repo, "worktree", "remove", "--force", str(unbudgeted.wt))
    git(unbudgeted.repo, "branch", "-D", "x")

    def broken(*_a):
        raise review.ReviewError("unable to read the repo")

    monkeypatch.setattr(review_change, "_says", broken)
    review_change.sweep()
    assert only()["closed"] is None


def test_a_record_is_not_closed_under_a_review_that_runs(desk, final):
    def gone():
        git(desk.repo, "worktree", "remove", "--force", str(desk.wt))
        git(desk.repo, "branch", "-D", "x")
        review_change.sweep()

    final.replies = [GOOD]
    final.meanwhile = gone
    ship_review.review("main", "x")
    rec = only()
    assert (rec["closed"], rec["reviews"][0]["verdict"]) == (None, "SHIP")
    review_change.sweep()
    assert only()["closed"] == "deleted"


def test_a_record_from_before_it_kept_its_folder_closes_too(desk, final, monkeypatch):
    only_final(final)
    (path,) = review_record.records_dir().glob("*.json")
    rec = json.loads(path.read_text())
    del rec["repo_dir"], rec["tip"]
    path.write_text(json.dumps(rec))
    monkeypatch.setattr("lumbergh.review_repos.repo_of", lambda _w: str(desk.repo))
    git(desk.repo, "merge", "-q", "--ff-only", "x")
    review_change.sweep()
    assert only()["closed"] == "landed"


# -- a rename just before something is recorded ----------------------------------------


@pytest.mark.parametrize("first", ["loop", "neon"])
def test_a_neon_round_right_after_a_rename_stays_on_the_one_record(
    desk, claude, monkeypatch, first
):
    if first == "loop":
        claude.replies = [SHIP]
        desk.queued()
    else:
        only_neon(desk, monkeypatch)
    git(desk.wt, "branch", "-m", "y")
    monkeypatch.chdir(desk.wt)
    assert lb.main(["review", "neon", "2", "SHIP"]) == 0
    rec = only()
    assert ([r["kind"] for r in rec["reviews"]], rec["branch"]) == ([first, "neon"], "y")
    assert desk.change.key == rec["key"]  # and the server, looking later, changes nothing
    assert len(only()["reviews"]) == 2


def test_a_final_review_right_after_a_rename_stays_on_the_one_record(desk, final, monkeypatch):
    only_neon(desk, monkeypatch)
    git(desk.wt, "branch", "-m", "y")
    final.replies = [GOOD]
    ship_review.review("main", "y")
    assert [r["kind"] for r in only()["reviews"]] == ["neon", "final"]


def test_a_rename_git_could_not_see_at_first_is_joined_later(desk, claude, monkeypatch):
    claude.replies = [SHIP]
    desk.queued()
    ready = only()["ready_at"]
    git(desk.wt, "branch", "-m", "y")
    monkeypatch.chdir(desk.wt)
    with monkeypatch.context() as m:
        m.setattr(review_record, "carried", lambda *_a: None)
        assert lb.main(["review", "neon", "1", "SHIP"]) == 0
    assert len(records()) == 2
    review_change.sweep()
    rec = only()
    assert ([r["kind"] for r in rec["reviews"]], rec["ready_at"]) == (["loop", "neon"], ready)


def test_work_that_landed_is_not_carried_to_a_renamed_branch(desk, monkeypatch):
    only_neon(desk, monkeypatch)
    git(desk.repo, "merge", "-q", "--ff-only", "x")
    git(desk.wt, "branch", "-m", "y")
    commit(desk.wt, "next")
    assert lb.main(["review", "neon", "1", "SHIP"]) == 0
    assert sorted((r["branch"], len(r["reviews"])) for r in records()) == [("x", 1), ("y", 1)]


def test_a_review_that_ends_after_its_branch_was_renamed_is_still_told(desk, final, monkeypatch):
    def rename():
        git(desk.wt, "branch", "-m", "y")
        monkeypatch.chdir(desk.wt)
        lb.main(["review", "neon", "1", "SHIP"])

    final.replies = [GOOD]
    final.meanwhile = rename
    ship_review.review("main", "x")
    assert [(r["kind"], r["verdict"]) for r in only()["reviews"]] == [
        ("final", "SHIP"),
        ("neon", "SHIP"),
    ]
    (told,) = review_events.runs().values()
    assert (told["end"]["change_cost_usd"], told["end"]["change_rounds"]) == (0.4, 0)


def test_a_rename_between_finding_a_record_and_writing_it_loses_nothing(desk, final, monkeypatch):
    """Another process (`lb review neon`) carries the record on just before the lock is had."""
    final.replies = [GOOD]
    real = review_record._locked

    def last_moment():
        monkeypatch.setattr(review_record, "_locked", real)
        review_record.renamed(desk.change.key, "another-key", "y")
        return real()

    final.meanwhile = lambda: monkeypatch.setattr(review_record, "_locked", last_moment)
    ship_review.review("main", "x")
    rec = only()
    assert (rec["key"], rec["reviews"][0]["verdict"]) == ("another-key", "SHIP")


@pytest.mark.parametrize("then", ["deleted", "renamed"])
def test_a_reviewed_commit_git_has_cleared_up_holds_nothing_open(desk, monkeypatch, then):
    only_neon(desk, monkeypatch)
    tip = git(desk.wt, "rev-parse", "HEAD")
    git(desk.wt, "commit", "-q", "--amend", "-m", "said better")
    if then == "renamed":
        git(desk.wt, "branch", "-m", "y")
    else:
        git(desk.repo, "worktree", "remove", "--force", str(desk.wt))
        git(desk.repo, "branch", "-D", "x")
    # as git gc leaves it, with the rename still in the branch's own history
    (desk.repo / ".git" / "objects" / tip[:2] / tip[2:]).unlink()
    review_change.sweep()
    rec = only()
    assert (rec["closed"], rec["branch"]) == (
        ("deleted", "x") if then == "deleted" else (None, "y")
    )


def test_one_renamed_amended_and_merged_has_landed(desk, monkeypatch):
    only_neon(desk, monkeypatch)
    git(desk.wt, "branch", "-m", "y")
    (desk.wt / "more").write_text("more")
    git(desk.wt, "add", "-A")
    git(desk.wt, "commit", "-q", "--amend", "-m", "said better")
    git(desk.repo, "merge", "-q", "--ff-only", "y")
    review_change.sweep()
    assert only()["closed"] == "landed"


def test_no_listing_names_the_repos_folder(desk, monkeypatch, capsys):
    only_neon(desk, monkeypatch)
    capsys.readouterr()
    assert lb.main(["review", "stats", "--json"]) == 0
    assert str(desk.repo) not in capsys.readouterr().out


# -- the backfill ------------------------------------------------------------------------


def _run_ending(name, at, took=10):
    return {
        "run_id": name,
        "at": at - took,
        "start": {"model": "opus"},
        "end": {"duration_s": took},
    }


@pytest.mark.parametrize("order", [1, -1])
def test_a_receipt_gets_the_run_that_ended_closest_to_it(order):
    now = float(int(time.time()))
    runs = [_run_ending("early", now - 100), _run_ending("own", now - 2)]
    got = review_record.new_review("final", ended_at=review_record.iso(now))
    review_record_backfill._match_runs([got], runs[::order])
    assert got["run_id"] == "own"


def test_a_receipt_whose_run_is_gone_does_not_take_anothers():
    now = float(int(time.time()))
    a, b = (
        review_record.new_review("final", ended_at=review_record.iso(t)) for t in (now - 90, now)
    )
    review_record_backfill._match_runs([a, b], [_run_ending("bs", now - 1)])
    assert (a["run_id"], b["run_id"]) == (None, "bs")


@pytest.mark.usefixtures("desk")
def test_backfill_never_writes_over_a_file(tmp_path, capsys, monkeypatch):
    out = tmp_path / "notes.jsonl"
    out.write_text("mine")
    called = []
    monkeypatch.setattr(review_record_backfill, "backfill", lambda *_a: called.append(1) or [])
    argv = ["review", "backfill", "--since", review_record.iso(_since()), "--out", str(out)]
    assert lb.main([*argv, "--save"]) == 2
    assert "is there already" in capsys.readouterr().out
    assert (out.read_text(), called) == ("mine", [])
    out.unlink()  # and one that turns up while it works
    monkeypatch.setattr(
        review_record_backfill, "backfill", lambda *_a: out.write_text("new") and []
    )
    assert lb.main(argv) == 2
    assert out.read_text() == "new"
