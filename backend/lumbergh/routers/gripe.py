"""The gripe button's endpoints (see lumbergh.gripe)."""

from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, UploadFile

from lumbergh import gripe

router = APIRouter(prefix="/api/gripe", tags=["gripe"])


@router.get("")
def gripe_status():
    """Whether this machine has the gripe button, and how many gripes wait to be sent."""
    cfg = gripe.config()
    return {"enabled": cfg is not None, "pending": gripe.pending() if cfg else 0}


@router.post("")
def send_gripe(
    note: Annotated[str, Form()] = "",
    page: Annotated[str, Form()] = "",
    images: list[UploadFile] | None = None,
):
    """Save the gripe, then try to send it and anything else still waiting.

    A sync handler on purpose: saving and sending run in the threadpool, never on the
    event loop (CLAUDE.md, "Debugging Event Loop Lag")."""
    cfg = gripe.config()
    if cfg is None:
        raise HTTPException(status_code=404, detail="the gripe button is off on this machine")
    files = images or []
    if len(files) > gripe.MAX_IMAGES:
        raise HTTPException(status_code=400, detail=f"at most {gripe.MAX_IMAGES} pictures")
    data = [f.file.read(gripe.MAX_IMAGE_BYTES + 1) for f in files]
    try:
        gid = gripe.save(note, page, data, cfg)
    except gripe.GripeError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    result = gripe.send_pending()
    if (gripe.refused_dir() / gid).is_dir():  # by this request's send or another's
        why = (gripe.refused_dir() / gid / "refused.txt").read_text().strip()
        raise HTTPException(status_code=422, detail=f"the desktop turned it down: {why}")
    return {
        "id": gid,
        # Another request's send may have taken this gripe along: what counts is that
        # it has left the outbox.
        "sent": not (gripe.outbox() / gid).exists(),
        "waiting": len(result["waiting"]),
    }
