"""Finding gh / npx when Lumbergh runs in the background with a smaller PATH than a
terminal (the laptop: gh in ~/miniconda3/bin, on PATH only after conda init in .bashrc)."""

import shutil

import pytest

from lumbergh import tools


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    # Only the fake HOME's folders: the machine's own /usr/bin (Fedora) or Homebrew may hold
    # a real gh or npx. bash is what find() asks, so it stays.
    slim = tmp_path / "slim"
    slim.mkdir()
    (slim / "bash").symlink_to(shutil.which("bash"))
    monkeypatch.setenv("PATH", str(slim))
    monkeypatch.setattr(tools, "SYSTEM_DIRS", ())
    tools.reset()
    yield
    tools.reset()


def _exe(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


def test_a_tool_on_the_path_is_used(monkeypatch, tmp_path):
    gh = _exe(tmp_path / "bin" / "gh")
    monkeypatch.setenv("PATH", f"{gh.parent}:/usr/bin:/bin")
    assert tools.find("gh") == str(gh)


def test_a_tool_only_the_interactive_shell_knows_is_found(tmp_path):
    gh = _exe(tmp_path / "condax" / "bin" / "gh")
    (tmp_path / ".bashrc").write_text(f'echo "welcome banner"\nexport PATH="{gh.parent}:$PATH"\n')
    assert tools.find("gh") == str(gh)


def test_miniconda_is_a_usual_place(tmp_path):
    gh = _exe(tmp_path / "miniconda3" / "bin" / "gh")
    assert tools.find("gh") == str(gh)


def test_nvm_node_bins_are_a_usual_place_for_npx(tmp_path):
    npx = _exe(tmp_path / ".nvm" / "versions" / "node" / "v24.1.0" / "bin" / "npx")
    assert tools.find("npx") == str(npx)


def test_a_missing_tool_is_none_and_the_answer_is_cached(monkeypatch):
    assert tools.find("gh") is None
    calls = []
    monkeypatch.setattr(tools, "_from_shell", lambda name: calls.append(name))
    assert tools.find("gh") is None
    assert calls == []  # not asked again
