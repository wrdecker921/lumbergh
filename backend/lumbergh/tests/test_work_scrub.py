"""`lb work scrub`: invented names, consistent across the file, and no free text."""

import json

from lumbergh import work_scrub as ws
from lumbergh.agent_cli import main as lb

T = 1_800_000_000.0


def ev(t, event_type, **f):
    return {"v": 1, "t": T + t, "type": event_type, "src": "backfill", **f}


def sess(name, kind, role, repo="lumbergh", parent=None, branch=None, ticket=None, state="idle"):
    return {"name": name, "kind": kind, "role": role, "repo": repo, "parent": parent,
            "branch": branch, "ticket": ticket, "state": state}  # fmt: skip


REAL = [
    ev(
        0,
        "snapshot",
        items=[
            {
                "item": "qua-337-upstream",
                "name": "qua-337-upstream",
                "kind": "code",
                "repo": "lumbergh",
                "branch": "feature/qua-337-upstream",
                "ticket": "QUA-337",
                "state": "idle",
                "stage": "building",
                "by": "derived",
                "note": "Billy said to keep the kricanovo hack",
                "since": T,
                "needs_you": {"on": True, "why": "Ask Billy about the kricanovo password"},
                "problem": {"on": False, "why": None},
                "blurb": "Rebasing onto my-local-changes for Billy",
                "rounds": 1,
            }
        ],
        sessions=[
            {
                **sess("remote-control", "coordinator", "strip", repo="projects"),
                "blurb": "Reading Billy's notes",
            },
            sess("lumbergh", "code", "none"),
            sess("gemini-neon-reviewer", "code", "none", repo="gemini-neon-reviewer"),
            sess(
                "qua-337-upstream",
                "code",
                "item",
                parent="lumbergh",
                branch="feature/qua-337-upstream",
                ticket="QUA-337",
            ),
            sess("second-brain-journal", "journal", "strip", repo="second-brain-journal"),
        ],
        sends=[
            {
                "id": "b1",
                "from": "remote-control",
                "to": "qua-337-upstream",
                "at": T,
                "label": "other",
                "text": "Prod shipped as ship/2026-12-31-1 (6bd920e); rebase onto my-local-changes",
            }
        ],
    ),
    ev(
        5,
        "session",
        **sess(
            "qua-342-model-label",
            "code",
            "item",
            parent="lumbergh",
            branch="feature/qua-342-model-label",
            ticket="QUA-342",
            state="working",
        ),
    ),
    ev(
        6,
        "stage",
        item="qua-342-model-label",
        stage="building",
        by="derived",
        note=None,
        since=T + 6,
    ),
    ev(
        10,
        "send",
        id="b2",
        **{"from": "qua-337-upstream"},
        to="gemini-neon-reviewer",
        at=T + 10,
        label="review_request",
        text="[qua-337 r2] Recheck only the fixes in ~/projects/gemini-neon-reviewer",
    ),
    ev(
        10,
        "review",
        item="qua-337-upstream",
        reviewer="gemini-neon-reviewer",
        round=2,
        phase="start",
        verdict=None,
        findings=None,
    ),
    ev(
        11,
        "stage",
        item="qua-342-model-label",
        stage="queued",
        by="derived",
        note="waiting for gemini-neon-reviewer",
        since=T + 11,
    ),
    ev(20, "send_end", id="b2", why="end_line"),
    ev(
        20,
        "review",
        item="qua-337-upstream",
        reviewer="gemini-neon-reviewer",
        round=2,
        phase="end",
        verdict="fix",
        findings=2,
    ),
    ev(
        21,
        "blurb",
        name="qua-337-upstream",
        text="committed: fix(ui): QUA-337 PR badge on lumbergh",
    ),
    ev(22, "blurb", name="remote-control", text="Told Billy the kricanovo ship is ready"),
    ev(
        23,
        "flag",
        item="qua-337-upstream",
        flag="needs_you",
        on=True,
        why="NEEDS FROM BILLY: pick qua names",
    ),
    ev(
        30,
        "stage",
        item="qua-337-upstream",
        stage="shipped",
        by="derived",
        note="ship/2026-12-31-1",
        since=T + 30,
    ),
    ev(31, "session", name="qua-337-upstream", state="gone"),
]


def scrubbed_text(events):
    return "\n".join(json.dumps(e) for e in events).lower()


def test_no_original_name_survives():
    out, used = ws.scrub(REAL)
    text = scrubbed_text(out)
    for name in ws.originals(REAL) | {
        "Billy",
        "kricanovo",
        "my-local-changes",
        "6bd920e",
        "projects",
    }:
        assert name.lower() not in text, name
    sessions = {x["name"] for x in REAL[0]["sessions"]} | {"qua-342-model-label"}
    assert sessions <= set(used)


def test_names_are_invented_by_role_and_consistent():
    out, used = ws.scrub(REAL)
    assert used["lumbergh"] == "tidepool"
    assert used["qua-337-upstream"] == "tp-41-saved-search"
    assert used["qua-342-model-label"] == "tp-42-csv-export"
    assert used["remote-control"] == "coordinator"
    assert used["gemini-neon-reviewer"] == "second-opinion"
    assert used["second-brain-journal"] == "daily-log"
    snap = out[0]
    (item,) = snap["items"]
    assert (item["item"], item["ticket"], item["branch"], item["repo"]) == (
        "tp-41-saved-search",
        "TP-41",
        "tp-41-saved-search",
        "tidepool",
    )
    by_name = {s["name"]: s for s in snap["sessions"]}
    assert by_name["tp-41-saved-search"]["parent"] == "tidepool"
    review = [e for e in out if e["type"] == "review"]
    assert {e["reviewer"] for e in review} == {"second-opinion"}
    assert [e["item"] for e in out if e["type"] == "stage"][-1] == "tp-41-saved-search"


def test_free_text_becomes_generic_labels_or_nothing():
    out, _ = ws.scrub(REAL)
    sends = {e["id"]: e["text"] for e in out if e["type"] == "send"}
    assert sends == {"b2": "Review request, round 2"}
    assert out[0]["sends"][0]["text"] == "Prompt"
    blurbs = [e["text"] for e in out if e["type"] == "blurb"]
    assert blurbs == ["Committed a change", ""]
    assert out[0]["items"][0]["note"] is None
    assert out[0]["items"][0]["blurb"] == ""
    assert out[0]["items"][0]["needs_you"] == {"on": True, "why": "Needs your answer"}
    notes = [e["note"] for e in out if e["type"] == "stage"]
    assert notes == [None, "waiting for second-opinion", "ship-1"]
    assert [e["why"] for e in out if e["type"] == "flag"] == ["Needs your answer"]


def test_times_and_shape_are_kept():
    out, _ = ws.scrub(REAL)
    assert [(e["t"], e["type"]) for e in out] == [(e["t"], e["type"]) for e in REAL]
    assert [e.get("verdict") for e in out if e["type"] == "review"] == [None, "fix"]


def test_a_given_map_wins():
    out, used = ws.scrub(REAL, {"qua-337-upstream": "tp-99-demo", "lumbergh": "harbor"})
    assert used["qua-337-upstream"] == "tp-99-demo"
    assert out[0]["items"][0]["repo"] == "harbor"
    assert out[0]["items"][0]["ticket"] == "TP-99"


def test_lb_work_scrub(tmp_path):
    src = tmp_path / "in.jsonl"
    src.write_text("".join(json.dumps(e) + "\n" for e in REAL))
    dst = tmp_path / "out.jsonl"
    names = tmp_path / "names.json"
    names.write_text(json.dumps({"remote-control": "lead"}))
    assert lb.main(["work", "scrub", str(src), str(dst), "--map", str(names)]) == 0
    text = dst.read_text().lower()
    assert "remote-control" not in text
    assert '"lead"' in text
    assert lb.main(["work", "scrub", str(src), str(src)]) == 2  # never over the original


def test_lb_work_scrub_does_not_write_over_its_map(tmp_path):
    from lumbergh.agent_cli import main as cli

    (tmp_path / "in.jsonl").write_text("")
    names = tmp_path / "names.json"
    names.write_text("{}")
    args = ["work", "scrub", str(tmp_path / "in.jsonl"), str(names), "--map", str(names)]
    assert cli.main(args) == 2
    assert names.read_text() == "{}"


def test_attached_files_do_not_survive():
    path = "/m/real-client/mock.png"
    flag = {"on": True, "why": "this?", "attach": [path]}
    item = {"item": "real", "name": "real", "repo": "r", "needs_you": flag, "blurb": ""}
    events = [
        {"v": 1, "t": 1, "type": "snapshot", "sessions": [], "items": [item], "sends": []},
        {"v": 1, "t": 2, "type": "flag", "item": "real", "flag": "needs_you", **flag},
    ]
    out, _names = ws.scrub(events)
    assert path not in json.dumps(out)
    assert path in ws.originals(events[:1])
    assert path in ws.originals(events[1:])
