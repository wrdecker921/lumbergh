"""Who may send a gripe or act on one: this machine and the tailnet (lumbergh.caller)."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from lumbergh import gripe
from lumbergh.caller import OUTSIDE
from lumbergh.routers import gripe as gripe_router

OWN = "http://192.168.1.5:8421"
GID = "20261218-031621-b96f"


@pytest.fixture
def call(tmp_path, monkeypatch):
    """GET or POST as a caller at an address, behind uvicorn's own forwarded-header rules."""
    monkeypatch.setattr(gripe, "CONFIG_DIR", tmp_path)
    app = FastAPI()
    app.include_router(gripe_router.router)
    served = ProxyHeadersMiddleware(app, trusted_hosts="127.0.0.1,::1")

    def go(address, path="/api/gripe", method="GET", **headers):
        client = TestClient(served, base_url=OWN, client=(address, 50000))
        return client.request(method, path, headers=headers)

    return go


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "::1",
        "::ffff:127.0.0.1",
        "100.64.0.1",
        "100.127.9.9",
        "fd7a:115c:a1e0::1",
        "192.168.1.5",  # this machine, by its own address
    ],
)
def test_this_machine_and_the_tailnet_are_let_in(call, address):
    assert call(address).status_code == 200


@pytest.mark.parametrize(
    "address",
    ["192.168.1.9", "10.0.0.2", "::ffff:192.168.1.9", "100.63.0.1", "100.128.0.1", "8.8.8.8", "x"],
)
def test_anyone_else_is_refused_with_a_clear_message(call, address):
    r = call(address)
    assert r.status_code == 403
    assert "this machine or over Tailscale" in r.json()["detail"]


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/api/gripe"), ("GET", "/api/gripe/list"), ("GET", "/api/gripe/version")]
    + [("GET", f"/api/gripe/{GID}/detail"), ("GET", f"/api/gripe/{GID}/image/img-1.png")]
    + [
        ("POST", f"/api/gripe/{GID}/{what}")
        for what in ("launch", "keep", "unkeep", "undo", "drop")
    ],
)
def test_every_gripe_endpoint_is_behind_it(call, method, path):
    assert call("192.168.1.9", path, method).status_code == 403
    assert call("127.0.0.1", path, method).status_code != 403


def test_an_outside_caller_cannot_claim_another_address(call):
    assert call("192.168.1.9", **{"X-Forwarded-For": "127.0.0.1"}).status_code == 403
    assert call("192.168.1.9", **{"X-Forwarded-For": "100.64.0.1"}).status_code == 403


def test_tailscale_serve_keeps_working(call):
    """It connects from loopback and passes the tailnet address on."""
    host = {"Host": "box.tail1.ts.net:8444", "Origin": "https://box.tail1.ts.net:8444"}
    r = call("127.0.0.1", **{"X-Forwarded-For": "100.101.1.1"}, **host)
    assert r.status_code == 200


def test_a_caller_the_dev_page_marked_is_refused(call):
    """Behind Vite everyone looks like this machine; Vite says who is not."""
    for why in ("address", ""):
        r = call("127.0.0.1", **{OUTSIDE: why})
        assert r.status_code == 403
        assert "over Tailscale" in r.json()["detail"]
    assert "own page" in call("127.0.0.1", **{OUTSIDE: "page"}).json()["detail"]


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": "http://192.168.1.5:9999"},
        {"Origin": "http://[bad"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "http://evil.example", "Host": "evil.example"},  # its name pointed here
    ],
)
def test_a_website_in_his_browser_cannot_send_one(call, headers):
    r = call("127.0.0.1", method="POST", **headers)
    assert r.status_code == 403
    assert "own page" in r.json()["detail"]


def test_the_page_itself_can(call):
    ours = {"Origin": OWN, "Host": "192.168.1.5:8421", "Sec-Fetch-Site": "same-origin"}
    assert call("192.168.1.5", **ours).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8421", "8.8.8.8", "", "[bad"])
def test_a_website_that_points_its_own_name_here_cannot_even_read(call, host):
    """Its page reads without an Origin: the name it was opened under gives it away."""
    assert call("127.0.0.1", "/api/gripe/list", Host=host).status_code == 403
