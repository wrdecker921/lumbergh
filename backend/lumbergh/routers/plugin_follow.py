"""One line about the followed plugin, and its Update button (see lumbergh.plugin_follow)."""

from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from lumbergh import plugin_follow

router = APIRouter(prefix="/api", tags=["plugin-follow"])


@router.get("/plugin-follow")
def plugin_follow_status():
    """On or off and why; the checked release and the installed version."""
    return plugin_follow.status()


@router.post("/plugin-follow/update")
async def plugin_follow_update():
    """Claude Code's own plugin update, against the checked copy only."""
    return await run_in_threadpool(plugin_follow.update)
