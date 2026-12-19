"""The usage log: names and numbers only, whatever is pushed at it, and never in the way."""

import asyncio
import importlib.machinery
import importlib.util
import json
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from lumbergh import usage, workstation
from lumbergh.routers import usage as usage_router

REPO = "acme-secret-repo"
TITLE = "Fix the Henderson invoice export"
PATH = "/home/someone/projects/acme-secret-repo/billing.py"
TYPED = "please rotate the hunter2 password"
PR = 48151
GID = "20261218-000000-abcd"
SECRETS = (REPO, TITLE, PATH, TYPED, str(PR), "Henderson", "hunter2", GID, "someone", "billing")


@pytest.fixture(autouse=True)
def log(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(usage, "BATCH_SECONDS", 0)
    monkeypatch.setattr(usage_router, "_windows", {60: [0.0, 0], 86400: [0.0, 0]})
    usage.reset()
    usage.know_routes(lambda: ["/api/sessions/{name}/prs"])
    yield tmp_path
    usage.reset()
    usage.know_routes(tuple)


def _events():
    usage.flush()
    if not usage.path().exists():
        return []
    db = sqlite3.connect(usage.path())
    rows = db.execute("SELECT name, ref, props, machine FROM events ORDER BY rowid").fetchall()
    db.close()
    return [(n, r, json.loads(p), m) for n, r, p, m in rows]


def _nothing_leaked(folder):
    usage.flush()
    for file in folder.glob("usage*"):
        raw = file.read_bytes()
        for secret in SECRETS:
            assert secret.encode() not in raw, (file.name, secret)


def test_names_titles_and_paths_never_reach_the_file_by_any_way_in(log, client):
    """Every way into the log, pushed with the things it must never hold."""
    texts = (REPO, TITLE, PATH, TYPED)
    for text in texts:
        usage.record(text)
        usage.record("nav.home", about=text, title=text)
        for name, allowed in usage.EVENTS.items():
            usage.record(name, about=text, **dict.fromkeys(allowed, text), repo=text)
            usage.record(name, about=text, **{k: [text] for k in allowed}, pr=PR)
        usage.session_sent(text, text)
        usage.session_state(text, text, text, 3.0)
        usage.backend_error(text, 500)
        usage.gripe_rows([{"id": GID, "status": text, "size": text, "title": text}])
        usage.gripe_rows([{"id": text, "status": "kept", "size": text, "title": text}])
        client.post("/api/usage", json={"events": [text, {"nav.home": text}, "nav.home"]})
        client.post("/api/usage", json={"events": ["nav.home"], "props": {"title": text}})
        client.post("/api/usage", json={text: text})
    _nothing_leaked(log)
    rows = _events()
    assert rows  # it did record, only not that
    for name, ref, props, machine in rows:
        assert name in usage.EVENTS
        assert ref is None or (len(ref) == 12 and int(ref, 16) >= 0)
        assert set(props) <= set(usage.EVENTS[name])
        assert machine in ("desktop", "laptop")


def test_nothing_typed_into_a_terminal_is_ever_stored(log):
    from lumbergh.session_manager import SessionManager

    class Pty:
        async def write_async(self, data):
            self.got = data

    class Managed:
        pty = Pty()

    manager = SessionManager()
    manager._sessions[REPO] = Managed()

    async def type_in():
        for ch in TYPED:
            await manager.handle_client_message(REPO, {"type": "input", "data": ch})
        await manager.handle_client_message(REPO, {"type": "input", "data": "\r"})
        usage._last_sent.clear()
        await manager.handle_client_message(REPO, {"type": "input", "data": TYPED + "\r"})

    asyncio.run(type_in())
    _nothing_leaked(log)
    sent = [(n, p) for n, _, p, _ in _events()]
    assert sent == [("session.sent", {"via": "terminal", "kind": "other"})] * 2


@pytest.mark.parametrize(
    ("data", "yes"),
    [
        ("\r", True),
        ("hello\r", True),
        ("h", False),
        ("\x1b\r", False),  # a new line in the box
        ("\\\r", False),
        ("\x1b[200~one\rtwo\x1b[201~", False),  # a paste
    ],
)
def test_what_counts_as_sending(data, yes):
    assert usage.submits(data) is yes


def test_a_held_enter_is_one_submission_and_costs_next_to_nothing():
    t = time.perf_counter()
    for _ in range(10_000):
        usage.session_sent("s", "terminal")
    assert time.perf_counter() - t < 0.5
    assert len(_events()) == 1


def test_the_same_thing_shares_a_ref_that_differs_per_machine(log):
    usage.record("review.first.start", about="a")
    usage.record("review.first.end", about="a", ok=True, seconds=3)
    usage.record("review.first.start", about="b")
    a, a2, b = (r[1] for r in _events())
    assert a == a2 != b
    usage.reset()
    (log / "usage.key").unlink()
    usage.record("review.first.start", about="a")
    assert _events()[-1][1] != a
    assert (log / "usage.key").stat().st_mode & 0o77 == 0
    assert usage.path().stat().st_mode & 0o77 == 0


def test_numbers_are_bounded_and_words_come_from_the_list():
    assert usage.clean("review.first.end", {"seconds": 3.14159, "usd": float("nan")}) == (
        "review.first.end",
        {"seconds": 3.14},
    )
    assert usage.clean("review.first.end", {"seconds": -1, "findings": 10**12, "ok": 1}) == (
        "review.first.end",
        {},
    )
    assert usage.clean("review.first.end", {"verdict": "ship it"}) == ("review.first.end", {})
    assert usage.clean("gripe.step", {"to": "kept", "size": "S"})[1] == {"to": "kept", "size": "S"}


def test_a_pr_number_fits_in_no_count():
    """Should somebody pass one by mistake: only times go that high."""
    for name, allowed in usage.EVENTS.items():
        kept = usage.clean(name, dict.fromkeys(allowed, PR))[1]
        assert set(kept) <= {"seconds", "waited"}, name


def test_it_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("LUMBERGH_USAGE", "off")
    workstation.setting.cache_clear()
    usage.record("nav.home")
    assert not usage.path().exists()
    monkeypatch.undo()
    workstation.setting.cache_clear()


def test_a_file_that_cannot_be_written_breaks_nothing_and_is_said_once(caplog, monkeypatch):
    usage.path().mkdir()
    for _ in range(3):
        usage.record("nav.home")
        for _ in range(100):
            if usage._thread is None or not usage._thread.is_alive():
                break
            time.sleep(0.01)
    assert sum("usage log cannot be written" in r.message for r in caplog.records) == 1
    monkeypatch.setattr(usage._queue, "put_nowait", lambda _i: 1 / 0)
    usage.record("nav.home")  # does not raise


def test_old_and_surplus_rows_go(monkeypatch):
    monkeypatch.setattr(usage, "KEEP_ROWS", 3)
    usage.record("nav.home", at=time.time() - 200 * 86400)
    for _ in range(5):
        usage.record("pr.list")
    assert len(_events()) == 6
    usage.record("nav.session")  # a new writer prunes first
    assert [n for n, *_ in _events()] == ["pr.list"] * 3 + ["nav.session"]


def test_gripes_count_from_now_and_each_step_once():
    rows = [{"id": GID, "status": "ready_to_try", "size": "S", "auto": True}]
    usage.gripe_rows(rows)  # what was there before is not news
    assert _events() == []
    usage.gripe_rows(rows)
    usage.gripe_rows([{**rows[0], "status": "kept", "kept_at": time.time()}])
    usage.gripe_rows([{**rows[0], "status": "kept"}])
    (event,) = _events()
    assert event[0] == "gripe.step"
    assert event[2]["to"] == "kept"
    assert event[2]["size"] == "S"
    assert event[2]["waited"] >= 0


def test_backend_errors_are_counted_by_route_template():
    app = FastAPI()

    @app.get("/api/sessions/{name}/prs")
    def prs(name: str):
        raise HTTPException(status_code=409, detail=name)

    app.add_middleware(usage.CountErrors)
    c = TestClient(app)
    for _ in range(3):
        c.get(f"/api/sessions/{REPO}/prs")
    c.get(f"/nowhere/{REPO}")
    got = {(p.get("route"), p["status"], p["times"]) for _, _, p, _ in _events()}
    assert got == {("/api/sessions/{name}/prs", 409, 3), (None, 404, 1)}


def test_the_real_apps_errors_keep_their_route(log):  # noqa: ARG001
    """Also those of included routers, which app.routes does not list one by one."""
    from lumbergh.main import app

    usage.know_routes(lambda: app.openapi()["paths"])
    c = TestClient(app)  # not entered: no startup
    c.get(f"/api/sessions/{REPO}/git/status")
    got = {(p.get("route"), p["status"]) for _, _, p, _ in _events()}
    assert got == {("/api/sessions/{name}/git/status", 404)}


# The page's endpoint


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(usage_router.router)
    return TestClient(app, base_url="http://localhost:8420", client=("127.0.0.1", 5))


def test_the_page_sends_names_and_only_its_own(client):
    r = client.post("/api/usage", json={"events": ["nav.home", "review.first.end", "pr.list", 3]})
    assert r.status_code == 204
    assert [n for n, *_ in _events()] == ["nav.home", "pr.list"]


def test_the_endpoint_has_caps_and_reads_nothing_back(client):
    assert client.get("/api/usage").status_code == 405
    assert client.post("/api/usage", content=b"x" * 5000).status_code == 413
    assert client.post("/api/usage", content=b"nope").status_code == 400
    assert client.post("/api/usage", json={"events": ["nav.home"] * 51}).status_code == 400
    codes = [
        client.post("/api/usage", json={"events": ["nav.home"] * 50}).status_code for _ in range(7)
    ]
    assert codes == [204] * 6 + [429]


def test_a_day_has_a_cap_too_so_nothing_can_push_the_history_out(client, monkeypatch):
    monkeypatch.setattr(usage_router, "PER_DAY", 120)
    codes = []
    for _ in range(4):
        codes.append(client.post("/api/usage", json={"events": ["nav.home"] * 50}).status_code)
        usage_router._windows[60][0] -= 61  # a minute later
    assert codes == [204, 204, 429, 429]


@pytest.mark.parametrize(
    ("headers", "ok"),
    [
        ({"origin": "http://localhost:8420", "sec-fetch-site": "same-origin"}, True),
        ({"origin": "https://example.com", "sec-fetch-site": "cross-site"}, False),
        ({"origin": "https://example.com"}, False),
        ({"host": "evil.example.com:8420"}, False),
        ({"x-lumbergh-outside": "address"}, False),
        ({"x-lumbergh-outside": "page"}, False),
    ],
)
def test_only_lumberghs_own_page_may_count(client, headers, ok):
    r = client.post("/api/usage", json={"events": ["nav.home"]}, headers=headers)
    assert r.status_code == (204 if ok else 403)


def test_it_works_inside_wsl_where_the_address_is_whatever_windows_hands_on():
    app = FastAPI()
    app.include_router(usage_router.router)
    c = TestClient(app, base_url="http://localhost:8420", client=("172.28.80.1", 5))
    h = {"origin": "http://localhost:8420"}
    assert c.post("/api/usage", json={"events": ["nav.home"]}, headers=h).status_code == 204


def test_the_pages_list_and_the_servers_are_the_same():
    ts = Path(__file__).parents[3] / "frontend" / "src" / "utils" / "track.ts"
    block = ts.read_text().split("export const TRACKED = [")[1].split("]")[0]
    assert tuple(x.strip(" ',\n") for x in block.split(",") if x.strip()) == usage.PAGE_EVENTS


# The summary


def _lb_usage():
    path = Path(__file__).parents[3] / "local" / "lb-usage"
    loader = importlib.machinery.SourceFileLoader("lb_usage", str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("lb_usage", loader))
    loader.exec_module(module)
    return module


def test_the_summary_says_who_waited_for_whom(log, monkeypatch, capsys):
    now = time.time() - 4000
    usage.record("review.first.start", about="r", at=now, of="pr")
    usage.record("review.first.end", about="r", at=now + 40, of="pr", ok=True, seconds=40, usd=0.2)
    usage.record("review.second.start", about="r", at=now + 340, of="pr")
    usage.record("review.second.end", about="r", at=now + 460, of="pr", confirmed=2)
    for at, name, props in (
        (0, "session.state", {"was": "working", "now": "idle", "seconds": 600}),
        (900, "session.sent", {"via": "terminal"}),
        (901, "session.state", {"was": "idle", "now": "working", "seconds": 901}),
        (1000, "session.state", {"was": "working", "now": "idle", "seconds": 99}),
        (1500, "session.sent", {"via": "script"}),  # not him
        (1600, "session.state", {"was": "working", "now": "idle", "seconds": 9}),
        (1700, "session.state", {"was": "idle", "now": "working", "seconds": 100}),  # a redraw
        (2500, "session.sent", {"via": "button"}),
        (2600, "session.state", {"was": "working", "now": "idle", "seconds": 9}),
    ):
        usage.record(name, about=REPO, at=now + at, kind="claude", **props)
    # A loop's round: handed back by itself, answered after fixing. Not a wait of anyone's.
    usage.record("review.first.end", about="loop", at=now, of="pr", ok=True, seconds=40)
    usage.record("review.second.start", about="loop", at=now + 1, of="pr", by_hand=False)
    usage.record("review.second.end", about="loop", at=now + 900, of="pr")
    usage.record("error.backend", route="/api/sessions/{name}/prs", status=500, times=4)
    usage.flush()
    monkeypatch.setenv("LUMBERGH_DATA_DIR", str(log))
    monkeypatch.setattr("sys.argv", ["lb-usage"])
    assert _lb_usage().main() == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "review: first pass 2 times typical 40s" in out
    assert "review: ready, until you sent it 1 times typical 5m" in out
    assert "review: second opinion 1 times typical 2m" in out
    assert "session: waiting for you 2 times typical 15m" in out
    assert "4 500 /api/sessions/{name}/prs" in out
    assert REPO not in out


def test_a_file_copied_from_another_install_reads_the_same(log, tmp_path, monkeypatch, capsys):
    usage.record("nav.home")
    usage.flush()
    copy = tmp_path / "from the old one.sqlite"
    copy.write_bytes(usage.path().read_bytes())
    copy.chmod(0o400)
    monkeypatch.setattr("sys.argv", ["lb-usage", "--file", str(copy)])
    assert _lb_usage().main() == 0
    assert "nav.home" in capsys.readouterr().out
    other = tmp_path / "notes.txt"
    other.write_text("not a database, a longer line so that it is read as one at all\n" * 20)
    monkeypatch.setattr("sys.argv", ["lb-usage", "--file", str(other)])
    assert _lb_usage().main() == 1
    assert "is not a usage log" in capsys.readouterr().out
    assert log
