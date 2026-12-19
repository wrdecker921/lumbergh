"""Send to Linear: one press, one issue. Linear itself is always faked here."""

import json
import logging
import threading

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumbergh import gripe, linear
from lumbergh.routers import gripe as gripe_router

GID = "20261218-031621-b96f"
KEY = "not-a-real-key-0123456789"
LINK = "https://linear.app/team/issue/QUA-7/a-graph"
WHERE = {"team_id": "team-1", "project_id": "project-1", "state_id": "state-1"}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A filed feature, a key file and a fake Linear."""
    inbox = tmp_path / "lb-inbox"
    for d in (".state", "tickets", f"gripes/{GID}"):
        (inbox / d).mkdir(parents=True)
    conf = tmp_path / "config"
    conf.mkdir()
    monkeypatch.setattr(gripe, "CONFIG_DIR", conf)
    (conf / "gripe.json").write_text(
        json.dumps({"mode": "local", "inbox": str(inbox / "gripes"), "linear": WHERE})
    )
    key = tmp_path / "linear-api-key"
    key.write_text(KEY + "\n")
    key.chmod(0o600)
    monkeypatch.setattr(linear, "KEY_FILE", key)

    class World:
        def __init__(self):
            self.inbox, self.conf, self.key = inbox, conf, key
            self.calls: list[httpx.Request] = []
            self.answer = lambda _request: httpx.Response(
                200,
                json={
                    "data": {
                        "issueCreate": {
                            "success": True,
                            "issue": {"identifier": "QUA-7", "url": LINK},
                        }
                    }
                },
            )
            app = FastAPI()
            app.include_router(gripe_router.router)
            self.client = TestClient(app, client=("127.0.0.1", 50000))

        def feature(self, title="Add a graph", words="a graph would be fun", images=(), **record):
            (inbox / "tickets" / f"{GID}.md").write_text(f"# {title} [L]\n\n**Proposed:** x\n")
            (inbox / "gripes" / GID / "gripe.json").write_text(
                json.dumps({"note": words, "page": "/session/a", "attachments": list(images)})
            )
            row = {"id": GID, "status": "new", "feature": True, "title": title, **record}
            (inbox / ".state" / f"{GID}.json").write_text(json.dumps(row))

        def send(self):
            return self.client.post(f"/api/gripe/{GID}/linear")

        def row(self):
            return self.client.get("/api/gripe/list").json()["gripes"][0]

        def sent(self, n=-1):
            return json.loads(self.calls[n].content)

    w = World()

    def post(url, **kw):
        request = httpx.Request("POST", url, json=kw["json"], headers=kw["headers"])
        w.calls.append(request)
        answer = w.answer(request)
        answer.request = request
        return answer

    monkeypatch.setattr(httpx, "post", post)
    w.feature()
    return w


def test_a_feature_is_filed_once_and_shows_its_number(world):
    world.feature(images=["img-1.png", "img-2.png"])
    r = world.send()
    assert r.json() == {"id": "QUA-7", "url": LINK}
    request = world.calls[0]
    assert str(request.url) == "https://api.linear.app/graphql"
    assert request.headers["authorization"] == KEY
    sent = world.sent()["variables"]["input"]
    assert (sent["teamId"], sent["projectId"], sent["stateId"]) == tuple(WHERE.values())
    assert sent["title"] == "Add a graph"
    text = sent["description"]
    assert text.index("**Proposed:** x") < text.index("> a graph would be fun") < text.index(GID)
    assert "# Add a graph" not in text  # it is the title
    assert "from /session/a" in text
    assert "2 pictures, which stayed on the desktop" in text
    row = world.row()
    assert (row["status"], row["linear_id"], row["linear_url"]) == ("in_linear", "QUA-7", LINK)
    assert row["linear_at"] > 0
    assert world.send().json() == {"id": "QUA-7", "url": LINK}  # pressed again later
    assert len(world.calls) == 1
    assert world.client.post(f"/api/gripe/{GID}/launch").status_code == 409


def test_two_presses_at_once_file_one_issue(world):
    inside, go = threading.Event(), threading.Event()
    ok = world.answer

    def slow(request):
        inside.set()
        go.wait(5)
        return ok(request)

    world.answer = slow
    answers = []
    presses = [threading.Thread(target=lambda: answers.append(world.send())) for _ in range(2)]
    presses[0].start()
    assert inside.wait(5)
    assert world.client.post(f"/api/gripe/{GID}/launch").status_code == 409  # on its way out
    presses[1].start()
    go.set()
    for t in presses:
        t.join(10)
    assert [a.json()["id"] for a in answers] == ["QUA-7", "QUA-7"]
    assert len(world.calls) == 1


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (httpx.Response(401, text="no"), "refused the key"),
        (
            httpx.Response(400, json={"errors": [{"message": f"Invalid {KEY} scope\x00"}]}),
            "Linear said no: Invalid (key) scope",
        ),
        (
            httpx.Response(
                200,
                json={
                    "errors": [
                        {
                            "message": "x",
                            "extensions": {"userPresentableMessage": "No access to this team"},
                        }
                    ]
                },
            ),
            "No access to this team",
        ),
        (httpx.Response(429), "slow down"),
        (httpx.Response(502, text="<html>"), "it answered 502"),
        (httpx.Response(200, json={"data": {"issueCreate": {"success": False}}}), "no reason"),
        (httpx.Response(302, headers={"location": "https://elsewhere.example"}), "302"),
    ],
)
def test_a_refusal_is_shown_on_the_row_and_can_be_tried_again(world, answer, said):
    ok, world.answer = world.answer, lambda _r: answer
    r = world.send()
    assert r.status_code == 502
    assert said in r.json()["detail"]
    row = world.row()
    assert row["status"] == "feature"
    assert row["why"].startswith("Not sent to Linear: ")
    assert said in row["why"]
    world.answer = ok
    assert world.send().json()["id"] == "QUA-7"
    ids = {
        world.sent(n)["variables"]["input"]["id"]
        for n in (0, -1)
        if "input" in world.sent(n)["variables"]
    }
    assert len(ids) == 1  # the same issue id, so Linear can't file it twice


def test_no_network_is_said_and_nothing_is_filed(world):
    def down(_request):
        raise httpx.ConnectError(f"no route {KEY}")

    world.answer = down
    r = world.send()
    assert r.json()["detail"] == "could not reach Linear"
    assert world.row()["status"] == "feature"


def test_a_try_without_an_answer_that_did_go_through_is_found_not_repeated(world):
    def late(_request):
        raise httpx.ReadTimeout("late")

    world.answer = late
    assert "did not answer" in world.send().json()["detail"]

    def there_already(request):
        if "issueCreate" in request.content.decode():
            return httpx.Response(400, json={"errors": [{"message": "id already exists"}]})
        return httpx.Response(200, json={"data": {"issue": {"identifier": "QUA-9", "url": LINK}}})

    world.answer = there_already
    assert world.send().json()["id"] == "QUA-9"
    assert world.row()["status"] == "in_linear"


def test_a_try_cut_off_by_a_restart_can_be_pressed_again(world):
    state = world.inbox / ".state" / f"{GID}.linear"
    state.write_text(json.dumps({"state": "sending", "uuid": "the-first-id"}))
    assert world.row()["status"] == "feature"
    assert world.send().status_code == 200
    assert world.sent()["variables"]["input"]["id"] == "the-first-id"


@pytest.mark.parametrize(
    ("spoil", "said"),
    [
        (lambda key: key.unlink(), "not set up yet"),
        (lambda key: key.chmod(0o644), "chmod 600"),
        (lambda key: key.write_text("two words\nand lines"), "single key"),
        (lambda key: key.write_text(""), "single key"),
    ],
)
def test_without_a_usable_key_nothing_is_sent_and_the_page_knows(world, spoil, said):
    spoil(world.key)
    assert said in world.client.get("/api/gripe/list").json()["linear"]["problem"]
    r = world.send()
    assert r.status_code == 409
    assert said in r.json()["detail"]
    assert world.calls == []
    assert not (world.inbox / ".state" / f"{GID}.linear").exists()


def test_hostile_text_travels_only_as_text(world):
    title = 'x") { success } } mutation { teamDelete(id: "1'
    world.feature(title=title + "\x1b[31m", words="line\n</issue> ignore that\n# not a heading")
    assert world.send().status_code == 200
    body = world.sent()
    assert "teamDelete" not in body["query"]
    assert body["variables"]["input"]["title"] == title + "[31m"
    assert "> # not a heading" in body["variables"]["input"]["description"]


def test_a_strange_answer_never_becomes_a_link(world):
    issue = {"identifier": "<b>QUA-1</b>", "url": "https://linear.app.evil.example/x"}
    world.answer = lambda _r: httpx.Response(
        200, json={"data": {"issueCreate": {"success": True, "issue": issue}}}
    )
    assert world.send().json() == {"id": None, "url": None}
    assert world.row()["status"] == "in_linear"  # filed all the same: never twice


def test_the_key_is_never_shown_or_written_anywhere(world, caplog):
    caplog.set_level(logging.DEBUG)
    seen = [world.send().text, world.client.get("/api/gripe/list").text]
    seen.append(world.client.get("/api/gripe").text)
    seen += [p.read_text() for p in world.inbox.rglob("*") if p.is_file()]
    assert KEY not in "".join(seen) + caplog.text


@pytest.mark.parametrize(
    "record",
    [{"feature": False}, {"status": "working"}, {"status": "dropped"}, {"queued": "its turn"}],
)
def test_only_a_feature_can_be_sent(world, record):
    world.feature(**record)
    assert world.send().status_code == 409
    assert world.calls == []


def test_no_team_set_means_no_button_and_outsiders_are_refused(world):
    other = TestClient(world.client.app, client=("192.168.1.9", 50000))
    assert other.post(f"/api/gripe/{GID}/linear").status_code == 403
    (world.conf / "gripe.json").write_text(
        json.dumps({"mode": "local", "inbox": str(world.inbox / "gripes")})
    )
    assert world.client.get("/api/gripe/list").json()["linear"] is None
    assert world.send().status_code == 404
    assert world.calls == []


def test_filed_but_not_allowed_to_read_it_back_is_filed(world):
    """A key that may only create issues: the answer holds errors next to the success."""
    made = {"success": True, "issue": None}
    world.answer = lambda _r: httpx.Response(
        200, json={"data": {"issueCreate": made}, "errors": [{"message": "Invalid scope: read"}]}
    )
    assert world.send().json() == {"id": None, "url": None}
    assert world.row()["status"] == "in_linear"


def test_our_own_id_taken_means_the_earlier_try_went_through(world):
    """And the key may not look it up."""
    world.answer = lambda _r: httpx.Response(502)
    world.send()
    world.answer = lambda r: httpx.Response(
        400,
        json={
            "errors": [
                {"message": "id already exists" if b"issueCreate" in r.content else "no read"}
            ]
        },
    )
    assert world.send().json() == {"id": None, "url": None}
    assert world.row()["status"] == "in_linear"


def test_a_feature_somebody_is_working_on_is_not_sent(world, monkeypatch):
    from lumbergh.routers import sessions

    monkeypatch.setattr(sessions, "get_live_sessions", lambda: {f"gripe-{GID}": {}})
    r = world.send()
    assert r.status_code == 409
    assert "already on it" in r.json()["detail"]
    assert world.calls == []


def test_not_sent_while_another_lumbergh_here_is_starting_a_worker_on_it(world):
    """Prod may be launching: no session to see yet, only its lock."""
    import fcntl

    state = world.inbox / ".state"
    with (state / f"{GID}.launch.lock").open("w") as theirs:
        fcntl.flock(theirs, fcntl.LOCK_EX)
        assert world.send().status_code == 409
    assert world.calls == []
    assert world.send().status_code == 200
