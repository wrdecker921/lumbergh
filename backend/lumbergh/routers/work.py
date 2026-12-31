"""The work board's feed and the said stage.

GET  /api/work                  the snapshot event, once (no stream)
GET  /api/work/events           server-sent events: the snapshot, then every change
POST /api/sessions/{name}/stage  `lb stage`: say a session's stage, with a note or a
                                 needs-you reason

The event format is in lumbergh.work_feed. Pages reach these by relative URL, so a
backend on another port (a demo on 8422) serves its own board unchanged.
"""

import asyncio
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from lumbergh import comms, said_stage, work_feed
from lumbergh.work_state import STAGES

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


@router.post("/api/sessions/{name}/stage")
def say_stage(name: str, body: StageBody):
    from lumbergh.routers.sessions import get_live_sessions, get_stored_sessions

    if body.stage not in STAGES:
        raise HTTPException(
            status_code=400,
            detail={"error": f"unknown stage {body.stage!r}", "stages": list(STAGES)},
        )
    if name not in get_stored_sessions() and name not in get_live_sessions():
        raise HTTPException(status_code=404, detail={"error": f"no session named {name}"})
    record = said_stage.say(name, body.stage, body.note, body.needs_you)
    # Saying its stage is the receiver saying it dealt with what it was sent (QUA-348).
    ended = comms.end_for_receiver(name, comms.STAGE)
    return {"session": name, **record, "ended_sends": ended}
