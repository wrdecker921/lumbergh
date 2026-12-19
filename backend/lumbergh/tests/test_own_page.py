"""Lumbergh answers its own page and scripts, and no other website's page: all of /api and
the live terminals (lumbergh.caller.OwnPageOnly), tried on the real app."""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from lumbergh.caller import OUTSIDE
from lumbergh.main import app

TERMINAL = "/api/session/no-such-session/stream"


def _client(host):
    return TestClient(app, base_url=f"http://{host}")  # not entered: no startup


# Every address he opens it by, with what the browser then says.
OWN = [
    ("localhost:8420", "http://localhost:8420"),  # both machines, also WSL from Windows
    ("127.0.0.1:8420", "http://127.0.0.1:8420"),
    ("[::1]:8420", "http://[::1]:8420"),
    ("billy-desktop:8420", "http://billy-desktop:8420"),
    ("100.101.1.1:8420", "http://100.101.1.1:8420"),
    ("192.168.1.5:8420", "http://192.168.1.5:8420"),
    ("box.tail1.ts.net:8444", "https://box.tail1.ts.net:8444"),  # tailscale serve
    ("box.tail1.ts.net", "https://box.tail1.ts.net"),
    ("box.tail1.ts.net:443", "https://box.tail1.ts.net"),
    ("fedora.local:8420", "http://fedora.local:8420"),
]

OTHERS = [
    {"origin": "https://example.com"},
    {"origin": "https://example.com", "sec-fetch-site": "cross-site"},
    {"origin": "null"},  # a file, or a page in a sandbox
    {"origin": ""},
    {"origin": "http://localhost:8420.evil.example"},  # looks like ours
    {"origin": "http://localhost.evil.example:8420"},
    {"origin": "http://evil.example/http://localhost:8420"},
    {"origin": "http://localhost:8420@evil.example"},
    {"origin": "http://localhost:8501"},  # another app on this machine
    {"origin": "file://localhost:8420"},
    {"sec-fetch-site": "cross-site"},  # no Origin: an image, a script tag
    {"sec-fetch-site": "same-site"},
    # A website that points a name of its own at this machine: its origin is then "right".
    {"host": "evil.example:8420", "origin": "http://evil.example:8420"},
    {"host": "evil.example:8420"},
    {"host": "ts.net.evil.example", "origin": "http://ts.net.evil.example"},
    {"host": "xts.net", "origin": "http://xts.net"},
    {OUTSIDE: "page"},  # Vite saw one
]


@pytest.mark.parametrize(("host", "origin"), OWN)
def test_its_own_page_may_call_by_whatever_address_he_opened_it(host, origin):
    h = {"host": host, "origin": origin}
    assert _client(host).get("/api/auth/status", headers=h).status_code == 200
    with _client(host).websocket_connect(TERMINAL, headers=h) as ws:
        assert ws.receive_json()["type"] in ("session_not_found", "error")  # it got in


@pytest.mark.parametrize("headers", OTHERS, ids=str)
def test_no_other_page_gets_an_answer(headers):
    c = _client("localhost:8420")
    for method, path in (
        ("GET", "/api/sessions"),
        ("POST", "/api/session/x/send"),
        ("DELETE", "/api/sessions/x"),
        ("GET", "/api/health"),
    ):
        r = c.request(method, path, headers=headers)
        assert (r.status_code, r.json()["detail"]) == (403, "Lumbergh only answers its own page")
        assert not [k for k in r.headers if k.startswith("access-control")]


@pytest.mark.parametrize("headers", OTHERS, ids=str)
@pytest.mark.parametrize("path", [TERMINAL, "/api/session/x/activity", "/api/glasses/stt"])
def test_no_other_page_opens_a_terminal(headers, path):
    with (
        pytest.raises(WebSocketDisconnect) as refused,
        _client("localhost:8420").websocket_connect(path, headers=headers),
    ):
        pass
    assert refused.value.code == 4403


def test_the_browsers_question_whether_it_may_is_not_answered_yes():
    """What prod said yes to on 2026-12-19."""
    ask = {
        "origin": "https://example.com",
        "access-control-request-method": "POST",
        "access-control-request-headers": "content-type",
    }
    r = _client("localhost:8420").options("/api/session/none/send", headers=ask)
    assert r.status_code == 403
    assert "access-control-allow-origin" not in r.headers


def test_scripts_say_nothing_of_a_page_and_are_let_in():
    """lb, lb-send, lb-read, lb-hook, the gripe scripts, health checks."""
    c = _client("localhost:8420")
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/auth/status").status_code == 200
    with c.websocket_connect(TERMINAL) as ws:
        assert ws.receive_json()["type"] in ("session_not_found", "error")
    # A link typed or opened by hand says "none".
    assert c.get("/api/health", headers={"sec-fetch-site": "none"}).status_code == 200


def test_a_call_from_the_dev_page_on_the_home_network_still_works_except_for_gripes():
    c = _client("localhost:8421")
    h = {OUTSIDE: "address"}
    assert c.get("/api/auth/status", headers=h).status_code == 200
    assert c.get("/api/gripe", headers=h).status_code == 403


def test_the_page_itself_is_a_public_file():
    r = _client("localhost:8420").get("/docs", headers={"sec-fetch-site": "cross-site"})
    assert r.status_code == 200  # a link to it from elsewhere opens


@pytest.mark.parametrize("path", ["/", "/session/x", "/docs", "/api/auth/status", "/glasses/"])
def test_no_website_can_show_it_inside_its_own_page(path):
    """In a hidden frame there, his click would still be his, on Lumbergh's own page."""
    for headers in ({}, {"origin": "https://example.com"}):
        r = _client("localhost:8420").get(path, headers=headers)
        assert r.headers["x-frame-options"] == "SAMEORIGIN"
        assert r.headers["content-security-policy"] == "frame-ancestors 'self'"
