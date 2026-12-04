"""The "open in editor" button: fixed command, validated path, never a shell."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import lumbergh.routers.editor as editor_router
from lumbergh import editor


@pytest.fixture
def setup(monkeypatch, tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("# hi")
    launched = []
    monkeypatch.setattr(editor_router, "get_session_workdir", lambda _n: tmp_path)
    monkeypatch.setattr(editor, "resolve_editor", lambda: "/usr/local/bin/zed")
    monkeypatch.setattr(editor, "launch", lambda exe, paths: launched.append((exe, paths)))
    app = FastAPI()
    app.include_router(editor_router.router)
    return TestClient(app), tmp_path, launched


def test_opens_the_session_folder(setup):
    client, root, launched = setup
    r = client.post("/api/sessions/s/open-in-editor")
    assert r.status_code == 200
    assert launched == [("/usr/local/bin/zed", [root])]


def test_opens_a_file_inside_the_folder(setup):
    client, root, launched = setup
    r = client.post("/api/sessions/s/open-in-editor", json={"path": "docs/README.md"})
    assert r.status_code == 200
    assert launched == [("/usr/local/bin/zed", [root, root / "docs" / "README.md"])]


def test_refuses_a_path_outside_the_session(setup):
    client, _root, launched = setup
    r = client.post("/api/sessions/s/open-in-editor", json={"path": "../../etc/passwd"})
    assert r.status_code == 403
    assert launched == []


def test_404_when_the_editor_is_not_installed(setup, monkeypatch):
    client, _root, launched = setup
    monkeypatch.setattr(editor, "resolve_editor", lambda: None)
    assert client.post("/api/sessions/s/open-in-editor").status_code == 404
    assert client.get("/api/editor").json()["available"] is False
    assert launched == []


def test_the_command_comes_from_config_never_the_request(monkeypatch):
    monkeypatch.setenv("LUMBERGH_EDITOR_CMD", "subl")
    monkeypatch.setattr(editor.shutil, "which", lambda c: f"/opt/{c}" if c == "subl" else None)
    assert editor.resolve_editor() == "/opt/subl"


def test_falls_back_to_local_bin(monkeypatch, tmp_path):
    monkeypatch.delenv("LUMBERGH_EDITOR_CMD", raising=False)
    monkeypatch.setattr(editor.shutil, "which", lambda _c: None)
    monkeypatch.setattr(editor.Path, "home", lambda: tmp_path)
    exe = tmp_path / ".local" / "bin" / "zed"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    assert editor.resolve_editor() == str(exe)


def test_launch_is_detached_and_shell_free(monkeypatch, tmp_path):
    calls = {}

    def fake_popen(args, **kw):
        calls.update(args=args, **kw)

    monkeypatch.setattr(editor.subprocess, "Popen", fake_popen)
    editor.launch("/usr/bin/zed", [tmp_path])
    assert calls["args"] == ["/usr/bin/zed", str(tmp_path)]
    assert calls["start_new_session"] is True
    assert "shell" not in calls
    assert calls["env"]["USER"]  # WSL launchers need it to find the distro


def _no_path_no_local(monkeypatch, tmp_path):
    monkeypatch.delenv("LUMBERGH_EDITOR_CMD", raising=False)
    monkeypatch.setattr(editor.shutil, "which", lambda _c: None)
    monkeypatch.setattr(editor.Path, "home", lambda: tmp_path / "home")


def _windows_zed(tmp_path):
    launcher = tmp_path / "c" / "Users" / "Someone" / "Zed" / "bin" / "zed"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/sh\n")
    launcher.chmod(0o755)
    return launcher


def test_under_wsl_finds_zeds_windows_launcher(monkeypatch, tmp_path):
    _no_path_no_local(monkeypatch, tmp_path)
    launcher = _windows_zed(tmp_path)
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    monkeypatch.setattr(editor, "WSL_ZED_GLOB", str(tmp_path / "c/Users/*/Zed/bin/zed"))
    assert editor.resolve_editor() == str(launcher)


def test_under_wsl_without_zed_installed_reports_none(monkeypatch, tmp_path):
    _no_path_no_local(monkeypatch, tmp_path)
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    monkeypatch.setattr(editor, "WSL_ZED_GLOB", str(tmp_path / "c/Users/*/Zed/bin/zed"))
    assert editor.resolve_editor() is None


def test_outside_wsl_the_windows_launcher_is_not_used(monkeypatch, tmp_path):
    _no_path_no_local(monkeypatch, tmp_path)
    _windows_zed(tmp_path)
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
    monkeypatch.setattr(editor, "WSL_ZED_GLOB", str(tmp_path / "c/Users/*/Zed/bin/zed"))
    assert editor.resolve_editor() is None


def test_a_configured_other_editor_never_falls_back_to_zed(monkeypatch, tmp_path):
    _no_path_no_local(monkeypatch, tmp_path)
    _windows_zed(tmp_path)
    monkeypatch.setenv("LUMBERGH_EDITOR_CMD", "subl")
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    monkeypatch.setattr(editor, "WSL_ZED_GLOB", str(tmp_path / "c/Users/*/Zed/bin/zed"))
    assert editor.resolve_editor() is None
