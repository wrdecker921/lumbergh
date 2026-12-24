"""Where Claude Code's OpenTelemetry export lands (see lumbergh.claude_telemetry).

Set ``OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:<port>/api/claude-telemetry`` and
``OTEL_EXPORTER_OTLP_PROTOCOL=http/json``: the exporter adds ``/v1/metrics`` and ``/v1/logs``.
Write-only, this machine only, and never from a browser page.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from lumbergh import claude_telemetry
from lumbergh.caller import OUTSIDE


def only_this_machine_and_no_page(request: Request) -> None:
    """Claude Code posts from this machine and is no browser: a page (any Origin) is refused,
    and so is any caller not on loopback."""
    client = request.client.host if request.client else ""
    if request.headers.get("origin") is not None or request.headers.get("sec-fetch-site"):
        raise HTTPException(status_code=403, detail="not taken from a web page")
    # Relayed in by the cloud tunnel, or passed on by the dev page's Vite: neither is this
    # machine's Claude, whatever address they arrive from.
    relayed = ("x-cloud-proxy-key", OUTSIDE, "x-lumbergh-via")
    if any(h in request.headers for h in relayed):
        raise HTTPException(status_code=403, detail="only taken from this machine")
    if client not in ("127.0.0.1", "::1", "localhost") and not client.startswith("::ffff:127."):
        raise HTTPException(status_code=403, detail="only taken from this machine")


router = APIRouter(
    prefix="/api/claude-telemetry",
    tags=["claude-telemetry"],
    dependencies=[Depends(only_this_machine_and_no_page)],
)


async def _take(kind: str, request: Request) -> dict:
    if "json" not in request.headers.get("content-type", "").lower():
        raise HTTPException(status_code=415, detail="send OTLP as http/json")
    size = request.headers.get("content-length")
    if size is not None and size.isdigit() and int(size) > claude_telemetry.MAX_BODY:
        raise HTTPException(status_code=413, detail="export too large")
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > claude_telemetry.MAX_BODY:
            raise HTTPException(status_code=413, detail="export too large")
    await run_in_threadpool(claude_telemetry.take, kind, raw)
    return {}  # OTLP's success answer: an empty partialSuccess


@router.post("/v1/metrics")
async def metrics(request: Request) -> dict:
    return await _take("metrics", request)


@router.post("/v1/logs")
async def logs(request: Request) -> dict:
    return await _take("logs", request)
