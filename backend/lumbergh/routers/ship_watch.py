"""What the merge watcher did, for the page (see lumbergh.ship_watch)."""

from fastapi import APIRouter

from lumbergh import ship_watch

router = APIRouter(prefix="/api", tags=["ship-watch"])


@router.get("/ship-watch")
def ship_watch_status():
    """On or off and why; the last merged tip it looked at and what it did with it."""
    return ship_watch.status()


@router.get("/ship-watch/busy")
def ship_watch_busy(except_session: str | None = None):
    """What is in flight, if anything (null when a restart is safe): what lb-ship asks.
    ``except_session``: the session running the ship, whose own turn does not count."""
    from lumbergh import self_update

    return {"busy": self_update.busy_reason(except_session)}


@router.get("/ship-watch/running")
def ship_watch_running():
    """The commit this backend started on: lb-ship checks a restart took the new code."""
    return {"commit": ship_watch.STARTED_ON}


@router.post("/ship-watch/seen")
def ship_watch_seen():
    """The page showed the notice; do not show it again."""
    ship_watch.mark_seen()
    return {"ok": True}


@router.post("/ship-watch/retry")
def ship_watch_retry():
    """Forget the last result, so the same tip is looked at again on the next check."""
    ship_watch.forget()
    return {"ok": True}
