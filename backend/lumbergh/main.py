"""
Lumbergh Backend - FastAPI server for tmux terminal streaming.

Run with: uv run python main.py
"""

import asyncio
import contextlib
import hashlib
import json
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from lumbergh import usage
from lumbergh.auth import AuthMiddleware
from lumbergh.auth import router as auth_router
from lumbergh.caller import OwnPageOnly
from lumbergh.constants import TMUX_CMD
from lumbergh.file_utils import get_file_language, list_project_files, validate_path_within_root
from lumbergh.git_utils import (
    get_commit_diff,
    get_commit_log,
    get_current_branch,
    get_full_diff_with_untracked,
    get_porcelain_status,
    get_range_diff,
    git_push,
    reset_to_head,
    revert_file,
    stage_all_and_commit,
)
from lumbergh.logging_setup import configure_logging
from lumbergh.models import (
    CommitInput,
    RevertFileInput,
    SelectOptionInput,
    SendInput,
    TmuxCommand,
)
from lumbergh.providers import ProviderDisabledError
from lumbergh.routers import agent, ai, backup, cloud, notes, sessions, settings, shared, tmux
from lumbergh.routers import bill as bill_router
from lumbergh.routers import claude_telemetry as claude_telemetry_router
from lumbergh.routers import comms as comms_router
from lumbergh.routers import editor as editor_router
from lumbergh.routers import glasses as glasses_router
from lumbergh.routers import gripe as gripe_router
from lumbergh.routers import plugin_follow as plugin_follow_router
from lumbergh.routers import review as review_router
from lumbergh.routers import self_update as self_update_router
from lumbergh.routers import ship_watch as ship_watch_router
from lumbergh.routers import usage as usage_router
from lumbergh.routers import worktrees as worktrees_router

configure_logging()
logger = logging.getLogger(__name__)


def install_session_hook() -> None:
    """Best-effort install of the Claude SessionStart identity hook."""
    from lumbergh import hook_installer

    try:
        hook_installer.ensure_installed()
    except Exception as exc:
        logger.warning("Could not install SessionStart hook: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """App lifespan handler - runs on startup/shutdown."""
    from lumbergh.diff_cache import diff_cache
    from lumbergh.idle_monitor import idle_monitor
    from lumbergh.routers.sessions import get_live_sessions, get_stored_sessions

    # Log any orphaned sessions (stored in TinyDB but no longer in tmux)
    live = set(get_live_sessions().keys())
    stored = set(get_stored_sessions().keys())
    orphaned = stored - live
    if orphaned:
        logger.info(f"Found {len(orphaned)} stored session(s) without tmux: {orphaned}")

    from lumbergh import stall_watchdog
    from lumbergh.constants import CONFIG_DIR, DEV_SANDBOX, PROD_CONFIG_DIR

    if DEV_SANDBOX and CONFIG_DIR.resolve() == PROD_CONFIG_DIR.resolve():
        # A sandbox on the real data would write prod's TinyDB: refuse outright.
        raise SystemExit("LUMBERGH_DEV_SANDBOX=1 needs LUMBERGH_DATA_DIR pointing at a copy")

    _stall_beat = stall_watchdog.start()

    if DEV_SANDBOX:
        logger.warning("DEV SANDBOX: data in %s; no auto-actions on sessions", CONFIG_DIR)
    else:
        install_session_hook()

    from lumbergh import agent_token, hook_state, schedules, session_attention

    agent_token.ensure_token()
    session_attention.load()
    hook_state.load()
    schedules.load()

    usage.know_routes(lambda: app.openapi()["paths"])

    # Start background services
    idle_monitor.observe_only = DEV_SANDBOX
    diff_cache.auto_fetch_enabled = not DEV_SANDBOX
    idle_monitor.start()
    diff_cache.start()

    from lumbergh import gripe, review_queue

    review_queue.resume()

    from lumbergh.backup_scheduler import backup_scheduler
    from lumbergh.routers.settings import get_settings
    from lumbergh.tunnel import cloud_tunnel

    _gripe_task = asyncio.create_task(gripe.retry_loop())
    from lumbergh import self_update

    _self_update_task = asyncio.create_task(self_update.loop())
    from lumbergh import plugin_follow

    _plugin_task = asyncio.create_task(plugin_follow.loop())
    from lumbergh import ship_watch

    _ship_watch_task = asyncio.create_task(ship_watch.loop())
    _heartbeat_task = None
    if not DEV_SANDBOX:
        backup_scheduler.start()

        # Fire startup telemetry (non-blocking) + periodic heartbeat
        from lumbergh.telemetry import heartbeat_loop, send_startup

        _telemetry_task = asyncio.create_task(send_startup())  # noqa: RUF006
        _heartbeat_task = asyncio.create_task(heartbeat_loop())

        # Start cloud tunnel for remote session access (if cloud is configured)
        if get_settings().get("cloudToken"):
            cloud_tunnel.start()

    yield

    if _heartbeat_task:
        _heartbeat_task.cancel()
    _gripe_task.cancel()
    _self_update_task.cancel()
    _plugin_task.cancel()
    _ship_watch_task.cancel()
    _stall_beat.cancel()

    # Stop background services
    cloud_tunnel.stop()
    backup_scheduler.stop()
    diff_cache.stop()
    idle_monitor.stop()
    await asyncio.to_thread(usage.flush)


class ETagMiddleware(BaseHTTPMiddleware):
    """Add ETag support to GET responses. Returns 304 if content unchanged."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        if request.method != "GET" or response.status_code != 200:
            return response

        # Read the response body
        body = b"".join(
            [
                chunk if isinstance(chunk, bytes) else chunk.encode()
                async for chunk in response.body_iterator
            ]
        )

        # Compute ETag from body hash
        etag = f'"{hashlib.md5(body).hexdigest()}"'

        # Check If-None-Match
        if_none_match = request.headers.get("if-none-match")
        if if_none_match == etag:
            return Response(status_code=304, headers={"ETag": etag})

        return Response(
            content=body,
            status_code=response.status_code,
            headers={**dict(response.headers), "ETag": etag},
            media_type=response.media_type,
        )


app = FastAPI(title="Lumbergh", description="Tmux session supervisor", lifespan=lifespan)


@app.exception_handler(ProviderDisabledError)
async def _provider_disabled(_request: Request, exc: ProviderDisabledError) -> Response:
    # One handler instead of try/except at every launch path: a gated provider
    # (see providers.is_enabled) is a client mistake, not a server fault.
    return JSONResponse(status_code=400, content={"detail": str(exc)})


app.include_router(auth_router)
app.include_router(ai.router)
app.include_router(notes.router)
app.include_router(sessions.router)
app.include_router(sessions.directories_router)
app.include_router(settings.router)
app.include_router(cloud.router)
app.include_router(backup.router)
app.include_router(shared.router)
app.include_router(tmux.router)
app.include_router(agent.router)
app.include_router(worktrees_router.router)
app.include_router(bill_router.router)
app.include_router(glasses_router.router)
app.include_router(comms_router.router)
app.include_router(editor_router.router)
app.include_router(review_router.router)
app.include_router(gripe_router.router)
app.include_router(usage_router.router)
app.include_router(claude_telemetry_router.router)
app.include_router(self_update_router.router)
app.include_router(plugin_follow_router.router)
app.include_router(ship_watch_router.router)

# Project root (parent of backend/)
PROJECT_ROOT = Path(__file__).parent.parent.parent

app.add_middleware(usage.CountErrors)
app.add_middleware(AuthMiddleware)
app.add_middleware(ETagMiddleware)
# Outermost, so it compresses what ETag has already hashed — the ETag stays a
# fingerprint of the real content and 304s keep working. The git graph is the
# reason: a 1000-commit payload is ~470KB raw and gets polled every 5 seconds,
# which is unusable from a phone.
app.add_middleware(GZipMiddleware, minimum_size=1000)
# Outside even that: another website's page gets no answer at all. There is no CORS here on
# purpose: the page is served from the same address as the API, also behind Vite.
app.add_middleware(OwnPageOnly)


@app.get("/api/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "ok"}


@app.get("/api/sandbox")
async def sandbox_info():
    """Whether this is the dev sandbox backend (the dev UI shows a banner if so)."""
    from lumbergh.constants import CONFIG_DIR, DEV_SANDBOX

    return {"sandbox": DEV_SANDBOX, "dataDir": str(CONFIG_DIR) if DEV_SANDBOX else None}


@app.get("/api/version")
async def version_check():
    """Check current version and whether an update is available."""
    from lumbergh.version_check import get_version_info

    return await get_version_info()


@app.get("/api/git/status")
async def git_status():
    """Get git status for the project."""
    from lumbergh.routers.sessions import _run_git

    try:
        branch = await _run_git(get_current_branch, PROJECT_ROOT)
        files = await _run_git(get_porcelain_status, PROJECT_ROOT)
        return {
            "branch": branch,
            "files": files,
            "clean": len(files) == 0,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/git/diff")
async def git_diff():
    """Get git diff for all changed files, including untracked files."""
    from lumbergh.routers.sessions import _run_git

    try:
        return await _run_git(get_full_diff_with_untracked, PROJECT_ROOT)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/git/log")
async def git_log(limit: int = 20):
    """Get recent commit history."""
    from lumbergh.routers.sessions import _run_git

    try:
        commits = await _run_git(get_commit_log, PROJECT_ROOT, limit)
        return {"commits": commits}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/git/commit/{commit_hash}")
async def git_commit_diff(commit_hash: str):
    """Get diff for a specific commit."""
    from lumbergh.routers.sessions import _run_git

    try:
        result = await _run_git(get_commit_diff, PROJECT_ROOT, commit_hash)
        if result is None:
            raise HTTPException(status_code=404, detail="Commit not found")
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/git/compare")
async def git_compare(base: str, head: str):
    """Get the cumulative diff between two commits."""
    from lumbergh.routers.sessions import _run_git

    try:
        result = await _run_git(get_range_diff, PROJECT_ROOT, base, head)
        if result is None:
            raise HTTPException(status_code=404, detail="Commit not found")
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/git/commit")
async def git_commit(body: CommitInput):
    """Stage all changes and create a commit."""
    from lumbergh.routers.sessions import GIT_WRITE_TIMEOUT, _run_git

    try:
        result = await _run_git(
            stage_all_and_commit, PROJECT_ROOT, body.message, timeout=GIT_WRITE_TIMEOUT
        )
        if "error" in result:
            raise HTTPException(status_code=500, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/git/reset")
async def git_reset():
    """Reset all changes to HEAD (discard all uncommitted changes)."""
    from lumbergh.routers.sessions import GIT_WRITE_TIMEOUT, _run_git

    try:
        result = await _run_git(reset_to_head, PROJECT_ROOT, timeout=GIT_WRITE_TIMEOUT)
        if "error" in result:
            raise HTTPException(status_code=500, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/git/revert-file")
async def git_revert_file(body: RevertFileInput):
    """Revert a single file to HEAD (discard changes for one file)."""
    from lumbergh.routers.sessions import GIT_WRITE_TIMEOUT, _run_git

    try:
        result = await _run_git(revert_file, PROJECT_ROOT, body.path, timeout=GIT_WRITE_TIMEOUT)
        if "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/git/push")
async def git_push_endpoint():
    """Push commits to remote repository."""
    from lumbergh.routers.sessions import GIT_WRITE_TIMEOUT, _run_git

    try:
        result = await _run_git(git_push, PROJECT_ROOT, timeout=GIT_WRITE_TIMEOUT)
        if "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/files")
async def list_files():
    """List files in the project directory."""
    from lumbergh.routers.sessions import _run_git

    try:
        files = await _run_git(list_project_files, PROJECT_ROOT)
        return {"files": files, "root": str(PROJECT_ROOT)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/files/{file_path:path}")
async def get_file(file_path: str, raw: bool = False):
    """Get contents of a specific file. Pass ?raw=1 for raw bytes."""
    try:
        full_path = PROJECT_ROOT / file_path

        # Security: ensure path doesn't escape project root
        if not validate_path_within_root(full_path, PROJECT_ROOT):
            raise HTTPException(status_code=403, detail="Access denied")

        if not full_path.exists():
            raise HTTPException(status_code=404, detail="File not found")

        if not full_path.is_file():
            raise HTTPException(status_code=400, detail="Path is not a file")

        if raw:
            return FileResponse(full_path)

        language = get_file_language(full_path)
        content = full_path.read_text(errors="replace")
        return {"content": content, "language": language, "path": file_path}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def _exit_copy_mode(session_name: str) -> None:
    """If the pane is in copy-mode, send 'q' to exit it."""
    mode = (await _run_tmux("display-message", "-p", "-t", session_name, "#{pane_mode}")).strip()
    if mode == "copy-mode":
        await _run_tmux("send-keys", "-t", session_name, "q")


async def _session_cwd(session_name: str) -> Path | None:
    """Resolve a tmux session's current pane directory."""
    try:
        out = await _run_tmux("display-message", "-p", "-t", session_name, "#{pane_current_path}")
    except Exception:
        return None
    path = out.strip()
    return Path(path) if path else None


async def _run_tmux(*args: str, input_data: str | None = None, timeout: float = 5.0) -> str:
    """Run a tmux command asynchronously with a timeout.

    Raises HTTPException on failure or timeout (e.g. tmux stuck in copy-mode).
    """
    proc = await asyncio.create_subprocess_exec(
        TMUX_CMD,
        *args,
        stdin=asyncio.subprocess.PIPE if input_data else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(input=input_data.encode() if input_data else None),
            timeout=timeout,
        )
    except TimeoutError:
        proc.kill()
        raise HTTPException(
            status_code=504,
            detail="tmux command timed out (is the pane in copy-mode?)",
        )
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=stderr.decode())
    return stdout.decode()


def _note_input(session_name: str) -> None:
    """Tell the idle monitor input just went in, so the reply counts as real work."""
    from lumbergh.idle_monitor import idle_monitor

    idle_monitor.note_input(session_name)


@app.post("/api/session/{session_name}/send")
async def send_to_session(session_name: str, body: SendInput):
    _note_input(session_name)
    """Send text to a tmux session using tmux send-keys or paste-buffer."""
    await _exit_copy_mode(session_name)
    text = body.text.rstrip("\n")

    if body.paste or len(text) > 128:
        # For a paste or large text, use load-buffer + paste-buffer (much faster than send-keys
        # which processes each character individually through tmux's key pipeline).
        # The buffer must NOT contain the trailing newline: paste-buffer -p wraps it
        # in bracketed-paste control codes, and an agent like Claude Code treats a
        # newline inside a bracketed paste as a literal newline (multi-line input)
        # rather than a submit. The Enter has to arrive as its own key press below.
        # A buffer of its own: all sessions share tmux's buffers, and without a name
        # paste-buffer takes the newest, which can be another send's text by then.
        buffer = f"lumbergh-{uuid.uuid4().hex}"
        await _run_tmux("load-buffer", "-b", buffer, "-", input_data=text)
        try:
            await _run_tmux("paste-buffer", "-b", buffer, "-t", session_name, "-d", "-p")
        except HTTPException:
            # tmux never drops named buffers by itself
            with contextlib.suppress(HTTPException):
                await _run_tmux("delete-buffer", "-b", buffer)
            raise
        if body.send_enter:
            await _run_tmux("send-keys", "-t", session_name, "Enter")
    else:
        # For short text, send-keys -l is fine
        await _run_tmux("send-keys", "-t", session_name, "-l", text)
        # Send Enter key separately (without -l so it's interpreted as a key)
        if body.send_enter:
            await _run_tmux("send-keys", "-t", session_name, "Enter")

    # Buffer the message for AI commit context
    if body.send_enter:
        from lumbergh.message_buffer import message_buffer

        message_buffer.add(session_name, body.text)
        usage.session_sent(session_name, "button")

    return {"status": "sent"}


@app.post("/api/session/{session_name}/interrupt")
async def interrupt_session(session_name: str):
    """Stop whatever the agent is doing, over HTTP rather than the terminal socket.

    Escape is the agent's interrupt key, but a phone's terminal WebSocket is
    routinely mid-reconnect (rotation, PWA resume, network flip) exactly when the
    user wants to stop a runaway agent — so this path does not depend on it.
    """
    await _exit_copy_mode(session_name)
    await _run_tmux("send-keys", "-t", session_name, "Escape")
    return {"status": "sent"}


# A picker deep enough to need this many keystrokes is not a picker.
MAX_PICKER_OPTIONS = 32


@app.post("/api/session/{session_name}/select-option")
async def select_session_option(session_name: str, body: SelectOptionInput):
    _note_input(session_name)
    """Answer an on-screen option picker by moving its highlight and confirming.

    Arrow keys rather than the digit shortcuts some prompts also accept: a picker
    that ignores an unsupported digit would read the Enter that follows as
    "confirm the highlighted row" and silently answer the wrong question.
    """
    if not 0 <= body.index < MAX_PICKER_OPTIONS:
        raise HTTPException(status_code=400, detail="option index out of range")
    await _exit_copy_mode(session_name)
    keys = ["Down"] * body.index + ["Enter"]
    await _run_tmux("send-keys", "-t", session_name, *keys)
    usage.session_sent(session_name, "button")
    return {"status": "sent"}


@app.post("/api/session/{session_name}/tmux-command")
async def send_tmux_command(session_name: str, cmd: TmuxCommand):
    """Send a tmux command to a session."""
    from lumbergh.routers.sessions import get_session_workdir

    if cmd.command == "new-window":
        workdir = get_session_workdir(session_name)
        await _run_tmux("new-window", "-t", session_name, "-c", str(workdir))
    elif cmd.command == "next-window":
        await _run_tmux("next-window", "-t", session_name)
    elif cmd.command == "prev-window":
        await _run_tmux("previous-window", "-t", session_name)
    elif cmd.command == "copy-mode":
        await _run_tmux("copy-mode", "-t", session_name)
    elif cmd.command == "copy-mode-cancel":
        await _run_tmux("send-keys", "-t", session_name, "q")
    elif cmd.command == "page-up":
        await _run_tmux("send-keys", "-t", session_name, "PageUp")
    elif cmd.command == "page-down":
        await _run_tmux("send-keys", "-t", session_name, "PageDown")
    else:
        raise HTTPException(status_code=400, detail=f"Unknown command: {cmd.command}")
    return {"status": "ok"}


@app.get("/api/session/{session_name}/copy-mode")
async def get_copy_mode(session_name: str):
    """Check if the tmux pane is in copy-mode."""
    mode = (await _run_tmux("display-message", "-p", "-t", session_name, "#{pane_mode}")).strip()
    return {"active": mode == "copy-mode"}


@app.websocket("/api/session/{session_name}/stream")
async def session_stream(
    websocket: WebSocket,
    session_name: str,
    cols: int | None = None,
    rows: int | None = None,
):
    """
    WebSocket endpoint for bidirectional terminal I/O with a tmux session.

    Uses session pooling to ensure one PTY per tmux session, even with
    multiple WebSocket clients (e.g., React StrictMode double-mounts).

    Query params ``cols`` / ``rows`` (optional) hint the initial PTY size so
    the first ``tmux attach`` doesn't land at 80x24 and reflow the agent's
    UI before the client's first resize message arrives.

    Messages from client:
    - {"type": "input", "data": "..."} - Send keystrokes to terminal
    - {"type": "resize", "cols": N, "rows": M} - Resize terminal

    Messages to client:
    - {"type": "output", "data": "..."} - Terminal output
    - {"type": "error", "message": "..."} - Error messages
    """
    from fastapi import WebSocketDisconnect

    from lumbergh.session_manager import session_manager

    await websocket.accept()

    initial_cols = cols if cols and 20 <= cols <= 500 else None
    initial_rows = rows if rows and 5 <= rows <= 200 else None

    try:
        # Register this client with the session manager
        await session_manager.register_client(
            session_name, websocket, initial_cols=initial_cols, initial_rows=initial_rows
        )

        # Read messages from client and forward to PTY
        while True:
            message = await websocket.receive_json()
            await session_manager.handle_client_message(session_name, message, sender=websocket)

    except ValueError as e:
        # Session doesn't exist (e.g., killed externally)
        try:
            await websocket.send_json({"type": "session_not_found", "message": str(e)})
        except Exception:  # noqa: S110 - best-effort error notification
            pass
        return
    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await websocket.send_json({"type": "error", "message": str(e)})
        except Exception:  # noqa: S110 - best-effort error notification
            pass
    finally:
        # Unregister client - PTY closes only when last client disconnects
        await session_manager.unregister_client(session_name, websocket)


def _wants_older_history(message: str) -> bool:
    """Whether an inbound activity frame is a request for the previous page."""
    try:
        return json.loads(message).get("type") == "more_history"
    except (ValueError, AttributeError):
        return False


@app.websocket("/api/session/{session_name}/activity")
async def session_activity(websocket: WebSocket, session_name: str):
    from fastapi import WebSocketDisconnect

    from lumbergh.activity.history import HistoryWindow
    from lumbergh.activity.resolve import resolve_adapter
    from lumbergh.routers.sessions import get_stored_sessions

    await websocket.accept()
    cwd = await _session_cwd(session_name)
    provider = get_stored_sessions().get(session_name, {}).get("agent_provider")
    adapter = resolve_adapter(session_name, cwd, provider)
    if adapter is None:
        await websocket.send_json({"type": "no_transcript", "id": "none"})
        await websocket.close()
        return

    stop = asyncio.Event()

    # Parse the transcript once, then hand it over newest-page-first. Streaming
    # every event as its own frame made opening a long session cost thousands of
    # round trips and client re-renders.
    window = HistoryWindow(await asyncio.to_thread(adapter.read_new))
    await websocket.send_json(
        {
            "type": "history",
            "events": [event.model_dump() for event in window.first_page()],
            "remaining": window.remaining,
        }
    )

    async def serve_requests():
        # The only thing a client asks for is more history; reading also detects
        # disconnect promptly.
        try:
            while True:
                message = await websocket.receive_text()
                if _wants_older_history(message):
                    await websocket.send_json(
                        {
                            "type": "history_older",
                            "events": [e.model_dump() for e in window.older_page()],
                            "remaining": window.remaining,
                        }
                    )
        except WebSocketDisconnect:
            stop.set()

    reader = asyncio.create_task(serve_requests())
    try:
        async for event in adapter.tail(stop):
            await websocket.send_json(event.model_dump())
    except WebSocketDisconnect:
        pass
    finally:
        stop.set()
        reader.cancel()


def mount_frontend(app: FastAPI):
    """Mount frontend static files if a built frontend is available."""
    from starlette.responses import FileResponse

    # Look for frontend dist in package data first, then source tree
    dist_dir = None
    pkg_dist = Path(__file__).parent / "frontend_dist"
    src_dist = Path(__file__).parent.parent.parent / "frontend" / "dist"

    if pkg_dist.is_dir() and (pkg_dist / "index.html").exists():
        dist_dir = pkg_dist
    elif src_dist.is_dir() and (src_dist / "index.html").exists():
        dist_dir = src_dist

    if dist_dir is None:
        return  # No frontend build found, API-only mode

    # Mount Vite's hashed assets
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    # Catch-all route for SPA - serves index.html for any non-API path
    index_html = dist_dir / "index.html"

    @app.get("/{path:path}")
    async def serve_frontend(path: str):
        # Don't intercept API routes
        if path.startswith("api/") or path == "api":
            raise HTTPException(status_code=404, detail="Not found")
        # Try to serve static file first (only within dist_dir)
        try:
            static_file = (dist_dir / path).resolve()
            if static_file.is_file() and str(static_file).startswith(str(dist_dir.resolve())):
                return FileResponse(str(static_file))
        except (ValueError, OSError):
            pass
        return FileResponse(str(index_html))


class _RevalidatedStatics(StaticFiles):
    """Static files that must be re-checked on every load, not heuristically cached.

    The HUD is a long-lived page on a device that is awkward to hard-reload — you cannot
    open devtools on a pair of glasses. Serving only ETag/Last-Modified let a browser
    keep a stale module indefinitely: a client fix shipped here and the glasses went on
    running the old code, which is exactly how a corrected WebSocket URL failed to take
    effect. `no-cache` still allows a 304, so revalidation is cheap — it just forbids
    using the cached copy without asking.
    """

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


_glasses_dir = PROJECT_ROOT / "glasses"
if _glasses_dir.is_dir():
    app.mount(
        "/glasses", _RevalidatedStatics(directory=str(_glasses_dir), html=True), name="glasses"
    )

mount_frontend(app)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8420)
