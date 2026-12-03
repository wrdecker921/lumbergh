"""GET /api/comms: recent sender -> receiver prompts for the session explorer."""

from fastapi import APIRouter

from lumbergh import comms

router = APIRouter(prefix="/api/comms")


@router.get("")
def recent_comms():
    return {"comms": comms.recent()}
