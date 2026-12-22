"""The gripe button: saved first, then sent; kept and retried when the other end is away."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumbergh import gripe
from lumbergh.routers import gripe as gripe_router

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\0" * 32


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "config"
    d.mkdir()
    monkeypatch.setattr(gripe, "CONFIG_DIR", d)
    return d


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(gripe_router.router)
    return TestClient(app, client=("127.0.0.1", 50000))


def _config(data_dir, **cfg):
    (data_dir / "gripe.json").write_text(json.dumps(cfg))


@pytest.fixture
def local(data_dir, tmp_path):
    inbox = tmp_path / "lb-inbox" / "gripes"
    _config(data_dir, mode="local", inbox=str(inbox), host_label="desktop")
    return inbox


@pytest.fixture
def fake_ssh(data_dir, tmp_path, monkeypatch):
    """An `ssh` on PATH that pipes into the real receiver (as the forced command would),
    or fails while `down` exists. Logs each call's arguments."""
    inbox = tmp_path / "far" / "gripes"
    down = tmp_path / "down"
    log = tmp_path / "ssh.log"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    ssh = bindir / "ssh"
    ssh.write_text(
        f'#!/bin/sh\necho "$@" >> {log}\n'
        f'[ -e {down} ] && {{ echo "ssh: connect to host: Connection timed out" >&2; exit 255; }}\n'
        f"exec {sys.executable} {gripe.RECEIVER} --inbox {inbox}\n"
    )
    ssh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    _config(data_dir, mode="ssh", target="me@desktop", host_label="laptop")
    return {"inbox": inbox, "down": down, "log": log}


def _post(client, note="the tabs are too dark", images=(), page="/session/x?tab=prs"):
    files = [("images", (f"whatever-{i}.bin", body, "image/png")) for i, body in enumerate(images)]
    return client.post("/api/gripe", data={"note": note, "page": page}, files=files or None)


def test_no_config_means_no_button(client, data_dir):
    assert client.get("/api/gripe").json() == {
        "enabled": False,
        "pending": 0,
        "refused": None,
        "local": False,
        "needs": 0,
    }
    assert _post(client).status_code == 404
    assert not (data_dir / "gripes").exists()


def test_an_unusable_config_also_means_no_button(client, data_dir):
    _config(data_dir, mode="ssh")  # no target
    assert client.get("/api/gripe").json()["enabled"] is False


def test_a_local_gripe_lands_in_the_inbox_with_its_pictures(client, local, data_dir):
    r = _post(client, images=[PNG, JPG])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sent"] is True
    assert body["waiting"] == 0
    filed = local / body["id"]
    doc = json.loads((filed / "gripe.json").read_text())
    assert doc["version"] == 1
    assert doc["note"] == "the tabs are too dark"
    assert doc["page"] == "/session/x?tab=prs"
    assert doc["host"] == "desktop"
    assert doc["attachments"] == ["img-1.png", "img-2.jpg"]  # named by content, not upload
    assert (filed / "img-2.jpg").read_bytes() == JPG
    assert (data_dir / "gripes" / "sent" / body["id"]).is_dir()
    assert client.get("/api/gripe").json() == {
        "enabled": True,
        "pending": 0,
        "refused": None,
        "local": True,
        "needs": 0,
    }


@pytest.mark.parametrize(
    ("note", "images", "said"),
    [
        ("", [], "say what bugged you"),
        ("x" * 5001, [], "under 5000"),
        ("hi", [b"<svg onload=alert(1)>"], "not a PNG"),
        ("hi", [PNG] * 6, "at most 5"),
        ("hi", [PNG + b"\0" * (10 * 1024 * 1024)], "over 10 MB"),
    ],
    ids=["empty", "long", "not-an-image", "too-many", "too-big"],
)
def test_bad_input_is_refused_and_nothing_is_kept(client, local, data_dir, note, images, said):
    r = _post(client, note=note, images=images)
    assert r.status_code == 400
    assert said in r.json()["detail"]
    assert not (data_dir / "gripes" / "outbox").exists()
    assert not local.exists()


def test_over_ssh_it_uses_the_key_and_short_timeouts(client, fake_ssh):
    r = _post(client)
    assert r.json()["sent"] is True
    args = fake_ssh["log"].read_text().split()
    assert args[args.index("-i") + 1].endswith("/.ssh/lb_gripe_ed25519")
    assert "BatchMode=yes" in args
    assert "ConnectTimeout=5" in args
    # Only to the desktop it was set up with, with this key, and with nothing else going along.
    assert "StrictHostKeyChecking=yes" in args
    assert any(
        a.startswith("UserKnownHostsFile=") and a.endswith("gripe_known_hosts") for a in args
    )
    assert args[args.index("-F") + 1] == "/dev/null"
    assert {
        "IdentitiesOnly=yes",
        "ClearAllForwardings=yes",
        "GlobalKnownHostsFile=/dev/null",
    } <= set(args)
    assert args[-1] == "me@desktop"
    assert (fake_ssh["inbox"] / r.json()["id"] / "gripe.json").is_file()


def test_when_the_desktop_is_away_the_gripe_waits_and_is_sent_later(client, fake_ssh):
    fake_ssh["down"].touch()
    first = _post(client).json()
    second = _post(client, note="and the font").json()
    assert (first["sent"], second["sent"]) == (False, False)
    assert second["waiting"] == 2
    # Down: the second gripe did not wait out the timeout behind the first.
    assert len(fake_ssh["log"].read_text().splitlines()) == 1 + 1
    assert client.get("/api/gripe").json()["pending"] == 2

    fake_ssh["down"].unlink()
    done = gripe.send_pending()
    assert sorted(done["sent"]) == sorted([first["id"], second["id"]])
    assert done["waiting"] == []
    assert sorted(p.name for p in fake_ssh["inbox"].iterdir()) == sorted(done["sent"])


def test_sent_over_ssh_it_is_gone_from_here_only_once_the_desktop_has_it(
    client, fake_ssh, data_dir
):
    body = _post(client, images=[PNG]).json()
    assert body["sent"] is True
    assert (fake_ssh["inbox"] / body["id"] / "img-1.png").is_file()
    left = [p for p in (data_dir / "gripes").rglob("*") if p.is_file()]
    assert left == []
    # Something that answers and is not our receiver (a shell, another machine's) got nothing.
    ssh = Path(fake_ssh["log"]).parent / "bin" / "ssh"
    ssh.write_text("#!/bin/sh\ncat >/dev/null\necho welcome\nexit 0\n")
    body = _post(client).json()
    assert (body["sent"], gripe.pending()) == (False, 1)


@pytest.mark.usefixtures("fake_ssh")
def test_a_big_one_on_a_slow_line_does_not_hold_up_the_rest(client, monkeypatch):
    real, limits = subprocess.run, []

    def slow_for_pictures(cmd, **kw):
        if cmd[0] == "ssh":
            limits.append(kw["timeout"])
            if len(kw["input"]) > 100_000:
                raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return real(cmd, **kw)

    monkeypatch.setattr(gripe.subprocess, "run", slow_for_pictures)
    assert _post(client, images=[PNG + b"\0" * 5_000_000]).json()["sent"] is False
    assert limits[0] > 100  # it was given longer, for its size
    body = _post(client, note="a small one").json()
    assert (body["sent"], body["waiting"]) == (True, 1)


def test_small_ones_go_first(client, fake_ssh):
    fake_ssh["down"].touch()
    big = _post(client, images=[PNG + b"\0" * 500_000]).json()["id"]
    small = _post(client, note="a small one").json()["id"]
    fake_ssh["down"].unlink()
    assert gripe.send_pending()["sent"] == [small, big]


def test_no_log_line_says_what_a_gripe_holds(client, fake_ssh, caplog):
    caplog.set_level("DEBUG", logger="lumbergh")
    _receiver_says(fake_ssh, 1, "refused: img-1.png is not a png image")
    _post(client, note="hunter2 on the page", images=[PNG])
    fake_ssh["down"].touch()
    _post(client, note="hunter2 again")
    said = caplog.text
    assert "refused by the receiver" in said
    for word in ("hunter2", "img-1", "png image"):
        assert word not in said


def test_one_turned_down_by_a_retry_is_told_on_the_form(client, fake_ssh):
    fake_ssh["down"].touch()
    _post(client)
    _receiver_says(fake_ssh, 1, "refused: the gripe is too big")
    gripe.send_pending()
    d = client.get("/api/gripe").json()
    assert (d["pending"], d["refused"]) == (0, "refused: the gripe is too big")
    assert gripe.send_pending() == {"sent": [], "waiting": [], "refused": []}  # not tried again


def test_a_second_target_is_tried_when_the_first_fails(client, data_dir, fake_ssh):
    ssh = Path(fake_ssh["log"]).parent / "bin" / "ssh"
    ssh.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> {fake_ssh["log"]}\n'
        'case "$*" in *first-host*) exit 255;; esac\n'
        f"exec {sys.executable} {gripe.RECEIVER} --inbox {fake_ssh['inbox']}\n"
    )
    _config(data_dir, mode="ssh", targets=["me@first-host", "me@second-host"])
    assert _post(client).json()["sent"] is True
    assert [line.split()[-1] for line in fake_ssh["log"].read_text().splitlines()] == [
        "me@first-host",
        "me@second-host",
    ]


def test_the_receiver_refusing_counts_as_not_sent(client, data_dir, tmp_path, monkeypatch):
    _config(data_dir, mode="local", inbox=str(tmp_path / "inbox"))
    monkeypatch.setattr(gripe, "RECEIVER", tmp_path / "missing-receiver")
    assert _post(client).json()["sent"] is False
    assert gripe.pending() == 1


@pytest.mark.parametrize(
    "cfg",
    [
        {"mode": "ssh", "targets": "me@desktop"},
        {"mode": "ssh", "targets": [""]},
        {"mode": "ssh", "target": "me@desktop", "key": 5},
        {"mode": "ssh", "target": "-oProxyCommand=x@desktop"},
        {"mode": "ssh", "target": "me@desktop -oX"},
        {"mode": "carrier-pigeon"},
        ["mode", "local"],
    ],
    ids=[
        "targets-string",
        "empty-target",
        "key-not-text",
        "an-option",
        "two-words",
        "unknown-mode",
        "not-an-object",
    ],
)
def test_a_malformed_config_turns_the_button_off(client, data_dir, cfg):
    (data_dir / "gripe.json").write_text(json.dumps(cfg))
    assert client.get("/api/gripe").json()["enabled"] is False


def _receiver_says(fake_ssh, code, text):
    ssh = Path(fake_ssh["log"]).parent / "bin" / "ssh"
    ssh.write_text(f"#!/bin/sh\ncat >/dev/null\necho '{text}' >&2\nexit {code}\n")


def test_a_refused_gripe_is_set_aside_and_does_not_block_the_next(client, fake_ssh, data_dir):
    _receiver_says(fake_ssh, 1, "refused: gripe.json is not a version 1 gripe with this id")
    r = _post(client)
    assert r.status_code == 422
    assert "turned it down" in r.json()["detail"]
    refused = list((data_dir / "gripes" / "refused").iterdir())
    assert len(refused) == 1
    assert "version 1" in (refused[0] / "refused.txt").read_text()
    assert gripe.pending() == 0

    fake_ssh["log"].parent.joinpath("bin", "ssh").write_text(
        f"#!/bin/sh\nexec {sys.executable} {gripe.RECEIVER} --inbox {fake_ssh['inbox']}\n"
    )
    assert _post(client).json()["sent"] is True


def test_a_busy_desktop_keeps_the_gripe_for_later(client, fake_ssh):
    _receiver_says(fake_ssh, 3, "busy: 20 gripes are still waiting for a ticket")
    body = _post(client).json()
    assert body["sent"] is False
    assert gripe.pending() == 1


@pytest.mark.usefixtures("local")
def test_a_gripe_sent_by_another_request_counts_as_sent(client, monkeypatch):
    real = gripe.send_pending

    def other_request_got_there_first():
        real()
        return {"sent": [], "waiting": [], "refused": []}

    monkeypatch.setattr(gripe, "send_pending", other_request_got_there_first)
    assert _post(client).json()["sent"] is True


def test_undo_drops_a_request_for_the_gripe_flow(client, local):
    inbox = local.parent
    (inbox / "tickets").mkdir(parents=True)
    gid = "20261218-031621-b96f"
    (inbox / "tickets" / f"{gid}.md").write_text("# t [S]\n")
    assert client.post(f"/api/gripe/{gid}/undo").json() == {"requested": True}
    assert (inbox / "requests" / f"{gid}.undo").exists()
    assert client.post("/api/gripe/20261218-000000-0000/undo").status_code == 404  # no ticket
    assert client.post("/api/gripe/..%2F..%2Fetc/undo").status_code == 404


@pytest.mark.usefixtures("fake_ssh")
def test_undo_is_refused_where_gripes_are_not_filed_locally(client):
    assert client.post("/api/gripe/20261218-031621-b96f/undo").status_code == 404


def test_the_gripe_records_are_listed_for_other_views(client, local):
    inbox = local.parent
    (inbox / ".state").mkdir(parents=True)
    gid = "20261218-031621-b96f"
    (inbox / ".state" / f"{gid}.json").write_text(
        json.dumps({"id": gid, "status": "ready_to_try", "title": "t", "secret": "no"})
    )
    (inbox / ".state" / "land.lock").write_text("")
    rows = client.get("/api/gripe/list").json()["gripes"]
    assert [r["status"] for r in rows] == ["ready_to_try"]
    assert "secret" not in rows[0]

    assert rows[0]["in_dev"] is False


GID = "20261218-031621-b96f"


def _gripe(local, note="the form blurs the page", images=()):
    """A filed gripe (as Billy sent it) with its ticket, in the local inbox."""
    inbox = local.parent
    (inbox / "tickets").mkdir(parents=True, exist_ok=True)
    (inbox / "tickets" / f"{GID}.md").write_text("# Stop the blur [S]\n\n<b>not html</b>\n")
    filed = local / GID
    filed.mkdir(parents=True)
    for name, data in images:
        (filed / name).write_bytes(data)
    (filed / "gripe.json").write_text(
        json.dumps(
            {
                "version": 1,
                "id": GID,
                "note": note,
                "page": "/session/x",
                "attachments": [n for n, _ in images],
            }
        )
    )
    return inbox


def test_a_gripes_detail_is_its_ticket_and_billys_own_words(client, local):
    _gripe(local, images=[("img-1.png", PNG)])
    d = client.get(f"/api/gripe/{GID}/detail").json()
    assert d["ticket"].startswith("# Stop the blur")
    assert "<b>not html</b>" in d["ticket"]  # text as written: the page shows it as text
    assert d["note"] == "the form blurs the page"
    assert d["page"] == "/session/x"
    assert d["images"] == ["img-1.png"]
    r = client.get(f"/api/gripe/{GID}/image/img-1.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content == PNG


@pytest.mark.parametrize(
    "name", ["gripe.json", "..%2Fgripe.json", "img-1.svg", "img-2.png", "img-1.png%00"]
)
def test_only_a_gripes_own_pictures_are_served(client, local, name):
    _gripe(local, images=[("img-1.png", PNG)])
    assert client.get(f"/api/gripe/{GID}/image/{name}").status_code == 404


def test_a_picture_that_is_not_one_is_not_served(client, local):
    _gripe(local, images=[("img-1.png", b"<svg onload=alert(1)>")])
    assert client.get(f"/api/gripe/{GID}/image/img-1.png").status_code == 404


@pytest.mark.parametrize("choice", ["keep", "unkeep", "drop", "undo"])
def test_choices_drop_a_request_for_the_gripe_flow(client, local, choice):
    inbox = _gripe(local)
    before = client.get("/api/gripe/version").json()["version"]
    assert client.post(f"/api/gripe/{GID}/{choice}").json() == {"requested": True}
    assert (inbox / "requests" / f"{GID}.{choice}").exists()
    assert client.get("/api/gripe/version").json()["version"] != before


def test_an_unknown_choice_is_refused(client, local):
    _gripe(local)
    assert client.post(f"/api/gripe/{GID}/explode").status_code == 404


def test_launch_needs_no_todo_so_any_lumbergh_here_can_start_the_worker(client, local, monkeypatch):
    """The gripe todos are in the dev sandbox's data; prod has the button too."""
    from lumbergh import todo_spawn, worktrees
    from lumbergh.routers import bill, sessions

    inbox = _gripe(local)
    (inbox / ".state").mkdir(exist_ok=True)
    (inbox / ".state" / f"{GID}.json").write_text(json.dumps({"id": GID, "title": "Too dark"}))
    monkeypatch.setattr(sessions, "get_live_sessions", dict)
    monkeypatch.setattr(worktrees, "all_entries", list)
    monkeypatch.setattr(todo_spawn, "existing_branches", lambda _r: {"dev"})
    monkeypatch.setattr(gripe_router, "_main_repo", lambda: "/repo/lumbergh")
    spawned = []
    monkeypatch.setattr(bill, "spawn", lambda b: spawned.append(b) or {"session": b.name})
    r = client.post(f"/api/gripe/{GID}/launch", json={"session": None})
    assert r.json() == {"session": f"gripe-{GID}"}
    body = spawned[0]
    assert (body.repo, body.branch, body.base_branch) == ("/repo/lumbergh", f"gripe/{GID}", "dev")
    assert body.task_intent == "Gripe: Too dark"
    assert (inbox / "requests" / f"{GID}.launched").exists()


def test_launch_says_so_before_the_flow_has_seen_the_ticket(client, local, monkeypatch):
    from lumbergh.routers import sessions

    _gripe(local)
    monkeypatch.setattr(sessions, "get_live_sessions", dict)
    r = client.post(f"/api/gripe/{GID}/launch")
    assert r.status_code == 409
    assert "try again" in r.json()["detail"]


def test_a_worker_branches_off_the_main_checkout_even_when_dev_runs_this(tmp_path, monkeypatch):
    def git(*args, cwd):
        subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)

    main, dev = tmp_path / "lumbergh", tmp_path / "lumbergh-dev"
    main.mkdir()
    git("init", "-q", "-b", "main", cwd=main)
    git(
        "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", "--allow-empty", cwd=main
    )
    git("worktree", "add", "-q", "-b", "dev", str(dev), cwd=main)
    for repo in (main, dev):
        monkeypatch.setattr(gripe, "REPO", repo)
        assert gripe_router._main_repo() == str(main)


def test_another_lumbergh_on_this_machine_cannot_start_a_second_worker(client, local, monkeypatch):
    """Prod and the dev sandbox share the gripes; neither sees the other's memory."""
    import fcntl

    from lumbergh.routers import sessions

    inbox = _gripe(local)
    (inbox / ".state").mkdir(exist_ok=True)
    monkeypatch.setattr(sessions, "get_live_sessions", dict)
    monkeypatch.setattr(gripe_router, "_launch", lambda *_a: {"session": "w"})
    with (inbox / ".state" / f"{GID}.launch.lock").open("w") as theirs:
        fcntl.flock(theirs, fcntl.LOCK_EX)
        r = client.post(f"/api/gripe/{GID}/launch")
        assert (r.status_code, r.json()["detail"]) == (409, "it is already starting")
    assert client.post(f"/api/gripe/{GID}/launch").status_code == 200
    # Nor while the other one is filing it in Linear.
    (inbox / ".state" / f"{GID}.linear").write_text('{"state": "sending"}')
    with (inbox / ".state" / "linear.lock").open("w") as theirs:
        fcntl.flock(theirs, fcntl.LOCK_EX)
        assert client.post(f"/api/gripe/{GID}/launch").status_code == 409
    assert client.post(f"/api/gripe/{GID}/launch").status_code == 200


def test_a_finished_gripe_the_flow_has_not_tested_yet_is_listed_as_waiting(client, local):
    inbox = _gripe(local)
    for d in (".state", "results"):
        (inbox / d).mkdir()
    state = inbox / ".state" / f"{GID}.json"

    def listed(**record):
        state.write_text(json.dumps({"id": GID, **record}))
        return client.get("/api/gripe/list").json()["gripes"][0]["status"]

    assert listed(status="working") == "working"
    before = client.get("/api/gripe/version").json()["version"]
    result = inbox / "results" / f"{GID}.json"
    result.write_text("{}")
    assert client.get("/api/gripe/version").json()["version"] != before  # the view refetches
    seen = result.stat().st_mtime
    assert listed(status="working") == "waiting"
    assert listed(status="needs_a_look", result_seen=1.0) == "waiting"  # sent back, done again
    assert listed(status="needs_a_look", result_seen=seen) == "needs_a_look"
    assert listed(status="needs_a_look") == "needs_a_look"  # to be retried: keeps its reason
    assert listed(status="ready_to_try", result_seen=1.0, merges=["x"]) == "ready_to_try"


def test_one_worker_per_gripe_however_often_it_is_launched(client, local, monkeypatch):
    """Billy's click and the gripe flow's own start may come at the same moment."""
    from lumbergh.routers import sessions

    _gripe(local)
    live = {}
    monkeypatch.setattr(sessions, "get_live_sessions", lambda: live)
    again = []

    def slow_launch(gid, _inbox):
        again.append(client.post(f"/api/gripe/{gid}/launch").status_code)
        return {"session": "w"}

    monkeypatch.setattr(gripe_router, "_launch", slow_launch)
    assert client.post(f"/api/gripe/{GID}/launch").status_code == 200
    assert again == [409]  # while it was starting
    live[f"gripe-{GID}"] = {}
    r = client.post(f"/api/gripe/{GID}/launch")
    assert r.status_code == 409
    assert "already on it" in r.json()["detail"]
    live.clear()
    live[f"gripe-{GID}-old-notes"] = {}  # not a worker's name
    assert client.post(f"/api/gripe/{GID}/launch").status_code == 200


def test_a_held_or_waiting_gripe_says_why(client, local):
    inbox = _gripe(local)
    (inbox / ".state").mkdir()

    def listed(**record):
        (inbox / ".state" / f"{GID}.json").write_text(json.dumps({"id": GID, **record}))
        row = client.get("/api/gripe/list").json()["gripes"][0]
        return row["status"], row["why"]

    assert listed(status="new", held="size M") == ("new", "size M")
    assert listed(status="new", held="a new button", feature=True) == ("feature", "a new button")
    assert listed(status="working", held="a new button", feature=True) == ("working", None)
    assert listed(status="new", queued="2 others are running") == ("queued", "2 others are running")
    assert listed(status="working", queued="old") == ("working", None)
    (inbox / "results").mkdir()
    (inbox / "results" / f"{GID}.json").write_text("{}")
    assert listed(status="needs_a_look", result_seen=1.0, why="tests failed") == ("waiting", None)


def test_the_one_answer_every_page_asks_for_counts_what_waits_for_billy(client, local):
    state = local.parent / ".state"
    state.mkdir(parents=True)
    for n, record in enumerate(
        [
            {"status": "new", "held": "size M"},
            {"status": "ready_to_try"},
            {"status": "needs_a_look"},
            {"status": "new", "queued": "2 others are running"},
            {"status": "new", "feature": True},
            {"status": "working"},
            {"status": "kept"},
            {"status": "dropped"},
        ]
    ):
        (state / f"20261218-00000{n}-aaaa.json").write_text(json.dumps(record))
    assert client.get("/api/gripe").json()["needs"] == 3


def test_a_warning_before_the_refusal_is_still_a_refusal(client, fake_ssh):
    """ssh may say something of its own first; the gripe must not wait for ever."""
    _receiver_says(fake_ssh, 1, "Warning: " + "x" * 400 + "\nrefused: bad attachments list")
    r = _post(client)
    assert r.status_code == 422
    assert "bad attachments" in r.json()["detail"]


def _with_second(inbox, **second):
    (inbox / ".state").mkdir(exist_ok=True)
    (inbox / ".state" / f"{GID}.json").write_text(
        json.dumps(
            {
                "id": GID,
                "status": "needs_a_look",
                "why": "The first version is on dev, the second is waiting: it needs a hand merge",
                "merges": ["x"],
                "second": {"head": "y", "at": 5.0, **second},
            }
        )
    )


def test_merge_is_only_taken_for_the_version_the_row_showed(client, local):
    inbox = _gripe(local)
    url = f"/api/gripe/{GID}/merge"
    req = inbox / "requests" / f"{GID}.merge"
    assert "waiting any more" in client.post(url, json={"head": "y"}).json()["detail"]
    _with_second(inbox, merge=False)
    row = client.get("/api/gripe/list").json()["gripes"][0]
    assert row["second"] == {"merge": False, "head": "y"}
    r = client.post(url, json={"head": "y"})
    assert (r.status_code, "hand merge" in r.json()["detail"]) == (409, True)
    _with_second(inbox, merge=True)
    for body in ({}, {"head": "older"}):
        r = client.post(url, json=body)
        assert (r.status_code, "newer version" in r.json()["detail"]) == (409, True)
    assert not req.exists()
    assert client.post(url, json={"head": "y"}).json() == {"requested": True}
    assert client.post(url, json={"head": "y"}).json() == {"requested": True}  # twice, asked once
    assert req.read_text() == "y"


@pytest.mark.parametrize("choice", ["undo", "keep_first"])
def test_choosing_otherwise_calls_off_a_merge_that_waits(client, local, choice):
    inbox = _gripe(local)
    _with_second(inbox, merge=True)
    client.post(f"/api/gripe/{GID}/merge", json={"head": "y"})
    assert client.post(f"/api/gripe/{GID}/{choice}", json={"head": "y"}).status_code == 200
    assert not (inbox / "requests" / f"{GID}.merge").exists()
    assert (inbox / "requests" / f"{GID}.{choice}").exists()


def test_keep_the_first_is_refused_once_the_second_is_in(client, local):
    """Pressed on a page that had not heard yet, it would keep both."""
    inbox = _gripe(local)
    (inbox / ".state").mkdir(exist_ok=True)
    (inbox / ".state" / f"{GID}.json").write_text(
        json.dumps({"id": GID, "status": "ready_to_try", "merges": ["x", "y"]})
    )
    r = client.post(f"/api/gripe/{GID}/keep_first", json={"head": "y"})
    assert r.status_code == 409
    assert not list((inbox / "requests").glob("*"))


def test_keep_is_for_the_version_the_row_showed(client, local):
    inbox = _gripe(local)
    (inbox / ".state").mkdir(exist_ok=True)
    (inbox / ".state" / f"{GID}.json").write_text(
        json.dumps({"id": GID, "status": "ready_to_try", "merges": ["x"], "landed_head": "v2"})
    )
    url = f"/api/gripe/{GID}/keep"
    assert client.post(url, json={"head": "v1"}).status_code == 409
    assert client.post(url, json={"head": "v2"}).status_code == 200
    assert (inbox / "requests" / f"{GID}.keep").read_text() == "v2"


def test_the_list_says_a_merge_is_under_way(client, local):
    inbox = _gripe(local)
    _with_second(inbox, merge=True)
    assert client.get("/api/gripe/list").json()["gripes"][0]["merging"] is False
    client.post(f"/api/gripe/{GID}/merge", json={"head": "y"})
    assert client.get("/api/gripe/list").json()["gripes"][0]["merging"] is True


def test_a_row_says_when_it_came_from_the_laptop(client, local):
    inbox = _gripe(local)
    (inbox / ".state").mkdir(exist_ok=True)
    for said, shown in (("laptop-wsl", "laptop-wsl"), ("laptop <b>", None), (None, None)):
        (inbox / ".state" / f"{GID}.json").write_text(
            json.dumps({"id": GID, "status": "new", "from": said})
        )
        assert client.get("/api/gripe/list").json()["gripes"][0]["sender"] == shown


def test_a_row_names_the_gripe_its_new_part_was_split_from(client, local):
    inbox = _gripe(local)
    (inbox / ".state").mkdir(exist_ok=True)
    for said, shown in (("20261218-110000-cccc", "20261218-110000-cccc"), ("x/../y", None)):
        (inbox / ".state" / f"{GID}.json").write_text(
            json.dumps({"id": GID, "status": "new", "split_from": said})
        )
        assert client.get("/api/gripe/list").json()["gripes"][0]["split_from"] == shown


def test_a_second_version_he_left_out_is_named_by_its_branch(client, local):
    inbox = _gripe(local)
    (inbox / ".state").mkdir(exist_ok=True)
    (inbox / ".state" / f"{GID}.json").write_text(
        json.dumps(
            {"id": GID, "status": "kept", "merges": ["x"], "left_out": {"branch": "gripe/z"}}
        )
    )
    assert client.get("/api/gripe/list").json()["gripes"][0]["left_out"] == "gripe/z"
