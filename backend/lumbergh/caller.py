"""Who may use the gripe endpoints: this machine and the Tailscale network.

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


def _own_page(request: Request, own: str | None) -> bool:
    """Not sent by another website's page: no Origin (a script), or the page's own, under a
    name only this machine or the tailnet answers to."""
    if request.headers.get("sec-fetch-site") == "cross-site":
        return False
    host = request.headers.get("host", "").lower()
    if not _own_name(host, own):  # a website's own name, pointed at this machine
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return True
    try:
        return urlsplit(origin).netloc.lower() == host
    except ValueError:
        return False


def _own_name(host: str, own: str | None) -> bool:
    try:
        name = urlsplit(f"//{host}").hostname or ""
    except ValueError:
        return False
    if not name:
        return False
    return not set(".:") & set(name) or name.endswith(".ts.net") or _nearby(name, own)


def only_own_page(request: Request) -> None:
    """Router dependency for the usage counts: 403 unless it comes from Lumbergh's own page.

    Not ``only_nearby``: on a laptop running Lumbergh inside WSL the browser's address is
    whatever Windows hands on, so an address says nothing there. This asks only which page
    sent it. That is enough for an endpoint that reads nothing back and stores names from a
    fixed list: the worst another device on the network can do, by opening Lumbergh's page
    itself, is add to a count, up to the endpoint's daily cap."""
    own = str((request.scope.get("server") or (None,))[0] or "") or None
    if OUTSIDE in request.headers or not _own_page(request, own):
        raise HTTPException(status_code=403, detail="counts are only taken from Lumbergh's page")


def only_nearby(request: Request) -> None:
    """Router dependency: 403 for anyone else."""
    server = request.scope.get("server") or (None, None)
    own = str(server[0]) if server[0] else None
    client = request.client.host if request.client else None
    outside = request.headers.get(OUTSIDE)
    if outside == "page" or (outside is None and not _own_page(request, own)):
        raise HTTPException(
            status_code=403, detail="gripes are only taken from Lumbergh's own page"
        )
    if outside is not None or not _nearby(client, own):
        raise HTTPException(
            status_code=403,
            detail="gripes are only taken from this machine or over Tailscale",
        )
