"""What the automatic update did, for the page (see lumbergh.self_update)."""

from fastapi import APIRouter

from lumbergh import self_update

router = APIRouter(prefix="/api", tags=["self-update"])


@router.get("/self-update")
def self_update_status():
    """On or off and why; the last check or update: from, to, what changed, how to go back."""
    return self_update.status()


@router.post("/self-update/seen")
def self_update_seen():
    """The page showed the notice; do not show it again."""
    self_update.mark_seen()
    return {"ok": True}
