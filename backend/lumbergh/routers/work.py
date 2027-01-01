"""The work board's feed and the said stage.

GET  /api/work                  the snapshot event, once (no stream)
GET  /api/work/events           server-sent events: the snapshot, then every change
POST /api/sessions/{name}/stage  `lb stage`: say a session's stage, with a note or a
                                 needs-you reason and its files; `queued` also starts
                                 a review loop where the repo asks for it (review_auto)

POST /api/sessions/{name}/answer `lb answer` and the Review panel: Billy's go, stop or pivot
                                 to a review loop that waits for him (review_answer)

The event format is in lumbergh.work_feed. Pages reach these by relative URL, so a
backend on another port (a demo on 8422) serves its own board unchanged.
"""

import asyncio
import json
import logging
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from lumbergh import caller, comms, review_answer, review_auto, said_stage, work_feed, work_state
from lumbergh.work_state import STAGES

logger = logging.getLogger(__name__)

router = APIRouter()

PING_SECONDS = 15.0


@router.get("/api/work")
async def work_snapshot():
    return await work_feed.hub.current()


@router.get("/api/work/events")
async def work_events(request: Request):
    hub = work_feed.hub
    first, queue = await hub.subscribe()

    async def stream():
        try:
            yield f"data: {json.dumps(first)}\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=PING_SECONDS)
                except TimeoutError:
                    if await request.is_disconnected() or not hub.subscribed(queue):
                        return
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            hub.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class StageBody(BaseModel):
    stage: str
    note: str | None = Field(default=None, max_length=2000)
    needs_you: str | None = Field(default=None, max_length=2000)
    # Files that go with needs_you, as absolute paths on this machine.
    attach: list[str] = Field(default_factory=list, max_length=10)


@router.post("/api/sessions/{name}/stage")
def say_stage(name: str, body: StageBody, request: Request):
    from lumbergh.routers.sessions import get_live_sessions, get_stored_sessions

    if body.stage not in STAGES:
        raise HTTPException(
            status_code=400,
            detail={"error": f"unknown stage {body.stage!r}", "stages": list(STAGES)},
        )
    if body.attach and not (body.needs_you or "").strip():
        raise HTTPException(status_code=400, detail={"error": "attach needs a needs_you"})
    if any(len(p) > 1000 or not Path(p).is_absolute() for p in body.attach):
        raise HTTPException(status_code=400, detail={"error": "attach takes absolute paths"})
    if name not in get_stored_sessions() and name not in get_live_sessions():
        raise HTTPException(status_code=404, detail={"error": f"no session named {name}"})
    record = said_stage.say(name, body.stage, body.note, body.needs_you, body.attach)
    # Saying its stage is the receiver saying it dealt with what it was sent (QUA-348).
    ended = comms.end_for_receiver(name, comms.STAGE)
    if body.stage == "queued" and not caller.is_nearby(request):
        # A review loop costs money with nobody looking: not for any device on the network.
        refused = "no review loop: those start only from this machine or over Tailscale"
        _not_coming(name, record["at"])
        return {"session": name, **record, "ended_sends": ended, "review": refused}
    try:
        queued = review_auto.on_stage(name, body.stage, record["at"])
    except Exception as e:  # the stage is said either way; say why no review follows
        logger.warning("could not queue a review of %s", name, exc_info=True)
        queued = f"could not queue a review: {getattr(e, 'detail', None) or e}"
        if body.stage == "queued":
            _not_coming(name, record["at"])
    return {"session": name, **record, "ended_sends": ended, "review": queued}


class AnswerBody(BaseModel):
    answer: str
    note: str | None = Field(default=None, max_length=review_answer.NOTE_MAX)
    # With go: the change's new cost cap in dollars, once per change.
    cap: float | None = None
    # The session `lb answer` ran in ($LUMBERGH_SESSION), if any: who passes the answer on.
    as_session: str | None = Field(default=None, max_length=200)


@router.post("/api/sessions/{name}/answer")
def answer_loop(name: str, body: AnswerBody, request: Request):
    """Only Billy answers: from a card, or through a coordinator that runs `lb answer` for
    him. A session at work can't approve a loop, its own or another's."""
    from lumbergh.routers.sessions import get_stored_sessions

    if not caller.is_nearby(request):  # a go starts paid reviews with nobody looking
        why = "answers are only taken from this machine or over Tailscale"
        raise HTTPException(status_code=403, detail={"error": why})
    by = body.as_session
    from_page = caller.from_own_page(request)
    if not by and not from_page:
        why = "say who passes it on: run `lb answer` in the coordinator's session, or use the card"
        raise HTTPException(status_code=403, detail={"error": why})
    if by:
        meta = get_stored_sessions().get(by) or {}
        if work_state.kind_of(by, meta.get("workdir"), meta.get("kind")) != "coordinator":
            why = f"{by} can't answer for Billy; he answers on the card or through the PC"
            raise HTTPException(status_code=403, detail={"error": why})
    source = "card" if from_page else "PC"
    try:
        return review_answer.answer(name, body.answer, body.note, by or "Billy", source, body.cap)
    except review_answer.AnswerError as e:
        raise HTTPException(status_code=e.status, detail={"error": str(e)}) from e


def _not_coming(name: str, at: float) -> None:
    try:
        review_auto.not_coming(name, at)
    except Exception:  # the settings or the folder can't be read: the said stage stands
        logger.warning("could not tell whether %s waits for a review", name, exc_info=True)
