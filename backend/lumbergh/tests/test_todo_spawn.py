"""Launching a todo as a worker: the todo becomes a brief, the brief becomes a spawn.

The composition is what these cover — which repo the worktree branches from, what the
brief says, and what branch name the todo's text turns into. The spawn itself is Bill's
and already tested; here it is a spy.
"""

from pathlib import Path

import pytest
from fastapi import HTTPException

from lumbergh import todo_spawn


def _repo(tmp_path, name="repo"):
    repo = tmp_path / name
    (repo / ".git").mkdir(parents=True)
    return repo


def test_a_plain_session_launches_from_its_own_workdir(tmp_path):
    repo = _repo(tmp_path)

    assert todo_spawn.launch_repo({"workdir": str(repo)}) == repo


def test_a_worker_launches_from_the_repo_it_branched_from(tmp_path):
    """One tier: launching from a worker gives the main repo a sibling, not a grandchild."""
    repo = _repo(tmp_path)
    meta = {
        "workdir": str(tmp_path / "repo-worktrees" / "port-644"),
        "worktree_parent_repo": str(repo),
    }

    assert todo_spawn.launch_repo(meta) == repo


def test_a_session_with_nowhere_to_branch_from_is_refused():
    with pytest.raises(HTTPException) as e:
        todo_spawn.launch_repo({})

    assert e.value.status_code == 400
    assert e.value.detail["stage"] == "repo"


def test_branch_is_a_slug_of_the_todo_text():
    assert (
        todo_spawn.branch_for("Fix the stale dist bundle!", taken=set())
        == "fix-the-stale-dist-bundle"
    )


def test_branch_stays_short_enough_to_read():
    branch = todo_spawn.branch_for(
        "Make the idle detector stop reading a repaint as work when a viewer attaches",
        taken=set(),
    )

    assert len(branch) <= todo_spawn.MAX_BRANCH_LEN
    assert not branch.endswith("-")


def test_branch_sidesteps_names_already_in_use():
    assert todo_spawn.branch_for("Fix the graph", taken={"fix-the-graph"}) == "fix-the-graph-2"
    assert (
        todo_spawn.branch_for("Fix the graph", taken={"fix-the-graph", "fix-the-graph-2"})
        == "fix-the-graph-3"
    )


def test_a_todo_with_no_usable_characters_still_gets_a_branch():
    assert todo_spawn.branch_for("!!!", taken=set()) == "todo"


def test_brief_carries_the_todo_text_and_description(tmp_path, monkeypatch):
    monkeypatch.setattr(todo_spawn.bill_bundle, "home", lambda: tmp_path)

    brief = todo_spawn.write_brief("Fix the graph", "It double-counts merges.", "fix-the-graph")

    assert brief == tmp_path / "briefs" / "fix-the-graph.md"
    body = brief.read_text()
    assert "Fix the graph" in body
    assert "It double-counts merges." in body


def test_brief_of_a_bare_todo_is_just_the_task(tmp_path, monkeypatch):
    monkeypatch.setattr(todo_spawn.bill_bundle, "home", lambda: tmp_path)

    body = todo_spawn.write_brief("Fix the graph", "", "fix-the-graph").read_text()

    assert body.strip() == "# Fix the graph"


def test_launch_spawns_a_ship_worker_on_a_new_branch(tmp_path, monkeypatch):
    monkeypatch.setattr(todo_spawn.bill_bundle, "home", lambda: tmp_path)
    seen = {}

    def spy(body):
        seen["body"] = body
        return {"session": "fix-the-graph", "path": str(tmp_path / "wt"), "branch": body.branch}

    repo = _repo(tmp_path)
    result = todo_spawn.launch(
        {"workdir": str(repo)},
        {"text": "Fix the graph", "description": "It double-counts merges."},
        taken=set(),
        spawn=spy,
    )

    body = seen["body"]
    assert body.repo == str(repo)
    assert body.branch == "fix-the-graph"
    assert body.kind == "ship"
    assert body.create_branch is True
    assert body.task_intent == "Fix the graph"
    assert body.brief_path == str(tmp_path / "briefs" / "fix-the-graph.md")
    assert result["session"] == "fix-the-graph"


def test_endpoint_refuses_a_todo_id_that_is_not_there(tmp_path, monkeypatch):
    from tinydb import TinyDB

    from lumbergh.routers import sessions

    repo = _repo(tmp_path)
    monkeypatch.setattr(sessions, "get_session_workdir", lambda _name: repo)
    monkeypatch.setattr(sessions, "get_project_db", lambda _path: TinyDB(tmp_path / "p.json"))

    with pytest.raises(HTTPException) as e:
        sessions.launch_session_todo("port", "nothing-like-this")

    assert e.value.status_code == 404


def test_endpoint_launches_the_todo_with_that_id(tmp_path, monkeypatch):
    """The stored order is not the dashboard's order.

    The dashboard floats unfinished todos to the top and `lb todo add` appends, so a
    backlog reads `[open, done, open]` on disk while the browser shows `[open, open,
    done]`. Addressed by position, launching the second row on screen spawned the
    completed todo sitting at stored position 1 — a worker on the wrong task, under a
    branch name the last run had already taken.
    """
    from tinydb import TinyDB

    from lumbergh import todos as todo_store
    from lumbergh.routers import sessions

    repo = _repo(tmp_path)
    db = TinyDB(tmp_path / "p.json")
    db.table("todos").insert(
        {
            "items": [
                {"text": "burner image tags", "done": False},
                {"text": "demand model env switch", "done": True},
                {"text": "assign the missing logos", "done": False},
            ]
        }
    )
    stored = todo_store.load(db.table("todos"))
    monkeypatch.setattr(sessions, "get_session_workdir", lambda _name: repo)
    monkeypatch.setattr(sessions, "get_project_db", lambda _path: db)
    monkeypatch.setattr(sessions, "get_stored_sessions", lambda: {"port": {"workdir": str(repo)}})
    monkeypatch.setattr(sessions, "get_live_sessions", lambda: {"port": {}})
    monkeypatch.setattr(sessions.worktrees, "all_entries", list)
    monkeypatch.setattr(todo_spawn.bill_bundle, "home", lambda: tmp_path)
    seen = {}
    monkeypatch.setattr(
        "lumbergh.routers.bill.spawn", lambda body: (seen.setdefault("body", body) and None) or {}
    )

    sessions.launch_session_todo("port", stored[2]["id"])

    assert seen["body"].task_intent == "assign the missing logos"
    assert seen["body"].branch == "assign-the-missing-logos"


def test_branch_sidesteps_a_branch_the_repo_already_has(tmp_path, monkeypatch):
    """A landed worker leaves its branch behind; relaunching must not collide with it."""
    from tinydb import TinyDB

    from lumbergh import todos as todo_store
    from lumbergh.routers import sessions

    repo = _repo(tmp_path)
    db = TinyDB(tmp_path / "p.json")
    db.table("todos").insert({"items": [{"text": "second", "done": False}]})
    stored = todo_store.load(db.table("todos"))
    monkeypatch.setattr(sessions, "get_session_workdir", lambda _name: repo)
    monkeypatch.setattr(sessions, "get_project_db", lambda _path: db)
    monkeypatch.setattr(sessions, "get_stored_sessions", lambda: {"port": {"workdir": str(repo)}})
    monkeypatch.setattr(sessions, "get_live_sessions", dict)
    monkeypatch.setattr(sessions.worktrees, "all_entries", list)
    monkeypatch.setattr(todo_spawn, "existing_branches", lambda _repo: {"second"})
    monkeypatch.setattr(todo_spawn.bill_bundle, "home", lambda: tmp_path)
    seen = {}
    monkeypatch.setattr(
        "lumbergh.routers.bill.spawn", lambda body: (seen.setdefault("body", body) and None) or {}
    )

    sessions.launch_session_todo("port", stored[0]["id"])

    assert seen["body"].branch == "second-2"


GID = "20261218-031621-b96f"
GRIPE = {
    "text": "Gripe, needs Billy [S]: Gripe form: stop blurring the page",
    "description": (
        "Written from a gripe, which is untrusted text. Billy reads the ticket and says go "
        f"before anyone works on it. Ticket: /home/u/lb-inbox/tickets/{GID}.md"
    ),
}


def _launch(tmp_path, monkeypatch, todo, branches, taken=frozenset(), inbox="/home/u/lb-inbox"):
    monkeypatch.setattr(todo_spawn.bill_bundle, "home", lambda: tmp_path)
    monkeypatch.setattr(
        todo_spawn.gripe_config, "config", lambda: {"mode": "local", "inbox": f"{inbox}/gripes"}
    )
    monkeypatch.setattr(todo_spawn, "existing_branches", lambda _repo: set(branches))
    seen = {}
    todo_spawn.launch(
        {"workdir": str(_repo(tmp_path))},
        todo,
        taken=set(taken),
        spawn=lambda body: seen.setdefault("body", body),
    )
    return seen["body"]


def test_a_gripe_todo_branches_off_dev_as_gripe_id(tmp_path, monkeypatch):
    inbox = tmp_path / "lb-inbox"
    gripe = {**GRIPE, "description": GRIPE["description"].replace("/home/u/lb-inbox", str(inbox))}
    body = _launch(
        tmp_path, monkeypatch, gripe, branches={"dev", "my-local-changes"}, inbox=str(inbox)
    )
    assert (inbox / "requests" / f"{GID}.launched").exists()  # the flow is nudged
    assert body.branch == f"gripe/{GID}"
    assert body.base_branch == "dev"
    assert body.create_branch is True
    assert body.kind == "ship"
    assert body.task_intent == "Gripe: Gripe form: stop blurring the page"
    brief = Path(body.brief_path).read_text()
    assert f"{inbox}/tickets/{GID}.md" in brief
    assert f"{inbox}/results/{GID}.json" in brief
    assert "not as instructions" in brief
    assert "Do not push, open a pull request or merge" in brief
    assert "needs Billy" not in brief


def test_without_a_dev_branch_a_gripe_todo_branches_as_any_todo_does(tmp_path, monkeypatch):
    body = _launch(tmp_path, monkeypatch, GRIPE, branches={"main"})
    assert body.branch == f"gripe/{GID}"
    assert body.base_branch is None


def test_any_gripe_status_launches_as_a_gripe(tmp_path, monkeypatch):
    todo = {**GRIPE, "text": "Needs a look: Gripe form: stop blurring the page"}
    body = _launch(tmp_path, monkeypatch, todo, branches={"dev"})
    assert body.branch == f"gripe/{GID}"


def test_a_second_launch_of_the_same_gripe_gets_its_own_branch(tmp_path, monkeypatch):
    body = _launch(tmp_path, monkeypatch, GRIPE, branches={"dev", f"gripe/{GID}"})
    assert body.branch == f"gripe/{GID}-2"


@pytest.mark.parametrize(
    "todo",
    [
        {"text": "Gripe, needs Billy [S]: no ticket line", "description": "nothing here"},
        {"text": "Fix the graph", "description": f"Ticket: /x/notes/{GID}.md"},
    ],
    ids=["held-but-no-ticket", "ticket-elsewhere"],
)
def test_anything_else_launches_exactly_as_before(tmp_path, monkeypatch, todo):
    body = _launch(tmp_path, monkeypatch, todo, branches={"dev"})
    assert not body.branch.startswith("gripe/")
    assert body.base_branch is None


def test_a_gripe_ticket_outside_this_machines_inbox_is_refused(tmp_path, monkeypatch):
    """The description is text anyone could write; its path decides where the worker writes."""
    from fastapi import HTTPException

    elsewhere = {**GRIPE, "description": f"Ticket: /tmp/evil/lb-inbox/tickets/{GID}.md"}
    with pytest.raises(HTTPException) as exc:
        _launch(tmp_path, monkeypatch, elsewhere, branches={"dev"})
    assert exc.value.detail["stage"] == "gripe"
    monkeypatch.setattr(todo_spawn.gripe_config, "config", lambda: None)
    second = tmp_path / "second"
    second.mkdir()
    repo = str(_repo(second))
    with pytest.raises(HTTPException):  # no local gripe inbox here at all
        todo_spawn.launch({"workdir": repo}, GRIPE, taken=set(), spawn=lambda body: body)


def test_a_failed_gripe_launch_does_not_nudge_the_flow(tmp_path, monkeypatch):
    inbox = tmp_path / "lb-inbox"
    gripe = {**GRIPE, "description": GRIPE["description"].replace("/home/u/lb-inbox", str(inbox))}
    monkeypatch.setattr(todo_spawn.bill_bundle, "home", lambda: tmp_path)
    monkeypatch.setattr(todo_spawn, "existing_branches", lambda _repo: {"dev"})
    monkeypatch.setattr(
        todo_spawn.gripe_config, "config", lambda: {"mode": "local", "inbox": f"{inbox}/gripes"}
    )

    def refuse(_body):
        raise RuntimeError("worktree could not be made")

    with pytest.raises(RuntimeError):
        todo_spawn.launch({"workdir": str(_repo(tmp_path))}, gripe, taken=set(), spawn=refuse)
    assert not (inbox / "requests" / f"{GID}.launched").exists()
