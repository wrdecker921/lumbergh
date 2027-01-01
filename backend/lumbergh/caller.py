"""Who may call Lumbergh: only its own page (all of /api and the terminals, ``OwnPageOnly``),
and for gripes only this machine and the Tailscale network.

A gripe can start a Claude worker with nobody looking, so it must come from Billy: not from
another device on the home network, and not from a website open in his browser.

Whose address ``request.client`` is:
- A direct connection: the real one. uvicorn reads X-Forwarded-For only from a loopback
  peer, so another device cannot claim an address.
- Through ``tailscale serve``: loopback, or the tailnet address it passes on. Tailnet only.
- Through the dev page (Vite): always loopback, whoever is behind it. Vite sees the real
  connection and marks outside callers (frontend/viteCallerGuard.ts); the mark is refused.
"""

import ipaddress
from collections.abc import Mapping
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

OUTSIDE = "x-lumbergh-outside"
_TAILSCALE = (
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fd7a:115c:a1e0::/48"),
)


def _nearby(address: str | None, own: str | None) -> bool:
    """Loopback, Tailscale's own ranges, or this machine calling its own address."""
    try:
        ip = ipaddress.ip_address(address or "")
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_loopback or any(ip in net for net in _TAILSCALE) or str(ip) == own


def own_page(headers: Mapping[str, str]) -> bool:
    """Not another website's page: one of Lumbergh's own, or no page at all.

    A browser says which page a request comes from, and no page can change that: ``Origin`` on
    every websocket and on every request that sends something or wants to read the answer,
    ``Sec-Fetch-Site`` on the rest where the address is https or localhost. Lumbergh's own page
    is the one whose origin is the very address the request was sent to, whatever that is:
    localhost, this machine's name, its Tailscale address. So there is no list to keep.

    Neither header: a script (lb, a hook, curl). Those are let in; what they may do is for the
    password or the agent token to say, as before."""
    host = headers.get("host", "").lower()
    if not _own_name(host):
        return False
    if headers.get("sec-fetch-site", "none") not in ("same-origin", "none"):
        return False
    origin = headers.get("origin")
    if origin is None:
        return True
    try:
        page = urlsplit(origin.lower())
        asked = urlsplit(f"{page.scheme}://{host}")
        usual = {"http": 80, "https": 443}.get(page.scheme)
        return bool(usual and page.hostname) and (
            (page.hostname, page.port or usual) == (asked.hostname, asked.port or usual)
        )
    except ValueError:
        return False


def _own_name(host: str) -> bool:
    """A name no website can have pointed here. One could point its own name at this machine
    (rebinding): its page would then have the right origin, and the name gives it away. An
    address is no name, and nobody outside can hand out a bare one, ``.local`` or ``.ts.net``."""
    try:
        name = (urlsplit(f"//{host}").hostname or "").removesuffix(".")
    except ValueError:
        return False
    if not name:
        return False
    if "." not in name and ":" not in name:
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return name.endswith((".ts.net", ".local", ".localhost"))


def _not_in_a_frame(send):
    async def say_so(message):
        if message["type"] == "http.response.start":
            extra = [
                (b"content-security-policy", b"frame-ancestors 'self'"),
                (b"x-frame-options", b"SAMEORIGIN"),
            ]
            message = {**message, "headers": [*message.get("headers", []), *extra]}
        await send(message)

    return say_so


class OwnPageOnly:
    """ASGI middleware, the outermost: nothing under /api and no websocket answers another
    website's page (``own_page``), not even to say what it would be allowed to ask.

    The terminal is a websocket, and browsers let any page open one anywhere: only the server
    can refuse. Pages and scripts themselves (not /api) are public files, but may not be shown
    inside another website: in a frame there, invisible and under his mouse, Lumbergh's page
    is still its own page, and his click is still his click."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        guarded = scope["type"] == "websocket" or (
            scope["type"] == "http" and scope.get("path", "").startswith("/api")
        )
        if scope["type"] == "http":
            send = _not_in_a_frame(send)
        if not guarded:
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        # Behind the dev page Vite sees the real caller, and says so.
        if headers.get(OUTSIDE) != "page" and own_page(headers):
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.close", "code": 4403})
        else:
            body = b'{"detail":"Lumbergh only answers its own page"}'
            head = [(b"content-type", b"application/json"), (b"content-length", b"%d" % len(body))]
            await send({"type": "http.response.start", "status": 403, "headers": head})
            await send({"type": "http.response.body", "body": body})


def only_own_page(request: Request) -> None:
    """Router dependency for the usage counts: 403 unless it comes from Lumbergh's own page.

    Not ``only_nearby``: on a laptop running Lumbergh inside WSL the browser's address is
    whatever Windows hands on, so an address says nothing there. This asks only which page
    sent it. That is enough for an endpoint that reads nothing back and stores names from a
    fixed list: the worst another device on the network can do, by opening Lumbergh's page
    itself, is add to a count, up to the endpoint's daily cap."""
    if OUTSIDE in request.headers or not own_page(request.headers):
        raise HTTPException(status_code=403, detail="counts are only taken from Lumbergh's page")


def from_own_page(request: Request) -> bool:
    """A browser showing Lumbergh's page sent it: not `lb`, and not a script that says nothing
    of where it comes from. (One on this machine could lie; this stops a mistake, not that.)"""
    headers = request.headers
    return "origin" in headers and "x-lumbergh-agent-token" not in headers and own_page(headers)


def is_nearby(request: Request) -> bool:
    """It comes from this machine or over Tailscale, and not through the dev page from outside."""
    server = request.scope.get("server") or (None, None)
    own = str(server[0]) if server[0] else None
    client = request.client.host if request.client else None
    return OUTSIDE not in request.headers and _nearby(client, own)


def only_nearby(request: Request) -> None:
    """Router dependency: 403 for anyone else."""
    outside = request.headers.get(OUTSIDE)
    if outside == "page" or (outside is None and not own_page(request.headers)):
        raise HTTPException(
            status_code=403, detail="gripes are only taken from Lumbergh's own page"
        )
    if not is_nearby(request):
        raise HTTPException(
            status_code=403,
            detail="gripes are only taken from this machine or over Tailscale",
        )
