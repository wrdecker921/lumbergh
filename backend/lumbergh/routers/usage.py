"""Takes the page's counts (see lumbergh.usage). Write-only: nothing can be read here."""

import json
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from lumbergh import usage
from lumbergh.caller import only_own_page

router = APIRouter(prefix="/api/usage", tags=["usage"], dependencies=[Depends(only_own_page)])

MAX_BYTES = 4096
MAX_EVENTS = 50
# Events, from every page together. The daily one is what a busy day stays far under: without
# it, something adding counts all night could push the older rows out of the log.
PER_MINUTE = 300
PER_DAY = 3000

_windows = {60: [0.0, 0], 86400: [0.0, 0]}
_lock = threading.Lock()


def _room(count: int) -> bool:
    now = time.monotonic()
    with _lock:
        for length, window in _windows.items():
            if not window[0] or now - window[0] >= length:
                window[:] = [now, 0]
            if window[1] + count > (PER_MINUTE if length == 60 else PER_DAY):
                return False
        for window in _windows.values():
            window[1] += count
        return True


@router.post("", status_code=204)
async def take(request: Request) -> Response:
    """``{"events": ["nav.home", ...]}``: names the page may send, anything else ignored."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BYTES:
            raise HTTPException(status_code=413, detail="too much at once")
    try:
        sent = json.loads(body)
    except (ValueError, RecursionError):
        raise HTTPException(status_code=400, detail="not JSON") from None
    names = sent.get("events") if isinstance(sent, dict) else None
    if not isinstance(names, list) or len(names) > MAX_EVENTS:
        raise HTTPException(status_code=400, detail="expected a short list of events")
    known = [n for n in names if isinstance(n, str) and n in usage.PAGE_EVENTS]
    if not _room(len(known)):
        raise HTTPException(status_code=429, detail="too many")
    for name in known:
        usage.record(name)
    return Response(status_code=204)
