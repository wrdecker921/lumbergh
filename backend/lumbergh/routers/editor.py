"""Open a session in the desktop editor (see lumbergh.editor)."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from lumbergh import editor
from lumbergh.file_utils import validate_path_within_root
from lumbergh.routers.sessions import get_session_workdir

router = APIRouter(prefix="/api", tags=["editor"])


@router.get("/editor")
def editor_status():
    """Whether the editor is installed here, so the UI can hide its button."""
    return {"available": editor.resolve_editor() is not None, "name": editor.editor_command()}


class OpenInEditorBody(BaseModel):
    # Optional file to open inside the folder, relative to the session's workdir.
    path: str | None = None


@router.post("/sessions/{name}/open-in-editor")
def open_in_editor(name: str, body: OpenInEditorBody | None = None):
    found = editor.resolve_editor()
    if found is None:
        raise HTTPException(
            status_code=404, detail=f"{editor.editor_command()} is not installed here"
        )
    workdir = get_session_workdir(name)
    paths = [workdir]
    if body and body.path:
        target = workdir / body.path
        if not validate_path_within_root(target, workdir):
            raise HTTPException(status_code=403, detail="Access denied")
        if not target.is_file():
            raise HTTPException(status_code=404, detail="File not found")
        paths.append(target)
    try:
        editor.launch(found, paths)
    except editor.NoDesktopError as e:
        raise HTTPException(
            status_code=409, detail=f"{editor.editor_command()} can't open here: {e}"
        ) from e
    return {"status": "opened", "editor": editor.editor_command(), "paths": [str(p) for p in paths]}
