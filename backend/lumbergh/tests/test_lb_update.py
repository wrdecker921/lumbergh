"""local/lb-update, run for real against a scratch machine laid out like the laptop:
a checkout at ~/repos/lumbergh that tracks a remote, an autostart.sh that starts it,
and a "backend" running from that checkout (a tiny HTTP server). Never against the
real ~/.config/lumbergh or the desktop's Lumbergh.
"""

import os
import shutil
import signal
import socket
import subprocess
import textwrap
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "local" / "lb-update"


def _git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo, rel, text, msg):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    _git(repo, "add", rel)
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", msg)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _pids_on(path):
    r = subprocess.run(["pgrep", "-f", str(path)], capture_output=True, text=True)
    return [int(p) for p in r.stdout.split()]


@pytest.fixture
def machine(tmp_path):
    home = tmp_path / "home"
    hub = tmp_path / "hub.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(hub))
    seed = tmp_path / "seed"
    _git(tmp_path, "clone", "-q", str(hub), str(seed))
    (seed / "local").mkdir()
    shutil.copy(SCRIPT, seed / "local" / "lb-update")
    _commit(seed, "local/lb-hook", "#!/bin/sh\necho hook v1\n", "hook")
    _commit(seed, "local/lb-update", SCRIPT.read_text(), "lb-update")
    _commit(seed, "frontend/package.json", '{"name": "f"}\n', "frontend")
    _commit(seed, "backend/uv.lock", "lock v1\n", "lock")
    _git(seed, "push", "-q", "origin", "HEAD:main")

    repo = home / "repos" / "lumbergh"
    repo.parent.mkdir(parents=True)
    _git(tmp_path, "clone", "-q", str(hub), str(repo))
    (repo / "local" / "lb-update").chmod(0o755)

    port = _free_port()
    # The "backend": a Python program at backend/.venv/bin/lumbergh serving HTTP.
    venv_bin = repo / "backend" / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    backend = venv_bin / "lumbergh"
    backend.write_text(
        textwrap.dedent(f"""\
            #!/usr/bin/env python3
            import http.server, socketserver
            socketserver.TCPServer.allow_reuse_address = True
            with socketserver.TCPServer(("127.0.0.1", {port}), http.server.SimpleHTTPRequestHandler) as s:
                s.serve_forever()
        """)
    )
    backend.chmod(0o755)
    autostart = home / ".config" / "lumbergh" / "autostart.sh"
    autostart.parent.mkdir(parents=True)
    autostart.write_text(
        'CHECKOUT="$HOME/repos/lumbergh"\n'
        'cd "$CHECKOUT/backend"\n'
        f'echo started >> "{tmp_path}/starts"\n'
        "exec .venv/bin/lumbergh\n"
    )
    (home / ".local" / "bin").mkdir(parents=True)
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    (fakebin / "npm").write_text(f'#!/bin/sh\necho "$PWD $*" >> "{tmp_path}/npm"\n')
    (fakebin / "npm").chmod(0o755)

    env = {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{fakebin}:{os.environ['PATH']}",
        "LUMBERGH_PORT": str(port),
    }
    for var in ("LUMBERGH_AUTOSTART", "LUMBERGH_DATA_DIR"):
        env.pop(var, None)
    procs = []

    def start_backend():
        p = subprocess.Popen(["bash", str(autostart)], env=env, start_new_session=True)
        procs.append(p)
        for _ in range(50):
            if (
                subprocess.run(
                    ["curl", "-s", "-o", "/dev/null", f"http://127.0.0.1:{port}/"]
                ).returncode
                == 0
            ):
                return
            time.sleep(0.1)
        raise AssertionError("fake backend never came up")

    m = type("M", (), {})()
    m.home, m.hub, m.seed, m.repo, m.port, m.env = home, hub, seed, repo, port, env
    m.backend, m.autostart, m.tmp = backend, autostart, tmp_path
    m.start_backend = start_backend
    yield m
    for pid in _pids_on(backend):
        os.kill(pid, signal.SIGTERM)
    for p in procs:
        p.kill()


def _run(m, *args):
    return subprocess.run(
        [str(m.repo / "local" / "lb-update"), *args],
        env=m.env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_it_updates_builds_installs_the_hook_and_restarts_the_identified_backend(machine):
    m = machine
    m.start_backend()
    old = _pids_on(m.backend)
    assert old
    _commit(m.seed, "local/lb-hook", "#!/bin/sh\necho hook v2\n", "new hook")
    _git(m.seed, "push", "-q", "origin", "HEAD:main")

    r = _run(m)
    assert r.returncode == 0, r.stderr + r.stdout
    assert _git(m.repo, "rev-parse", "HEAD") == _git(m.seed, "rev-parse", "HEAD")
    assert "run build" in (m.tmp / "npm").read_text()
    assert "hook v2" in (m.home / ".local" / "bin" / "lb-hook").read_text()
    new = _pids_on(m.backend)
    assert new
    assert not set(old) & set(new)  # stopped and started again
    assert "back on" in r.stdout


def test_dry_run_changes_nothing(machine):
    m = machine
    m.start_backend()
    old = _pids_on(m.backend)
    head = _git(m.repo, "rev-parse", "HEAD")
    _commit(m.seed, "README.md", "x\n", "docs")
    _git(m.seed, "push", "-q", "origin", "HEAD:main")

    r = _run(m, "--dry-run")
    assert r.returncode == 0, r.stderr + r.stdout
    assert "would fast-forward" in r.stdout
    assert "(dry run) kill" in r.stdout
    assert _git(m.repo, "rev-parse", "HEAD") == head
    assert not (m.tmp / "npm").exists()
    assert not (m.home / ".local" / "bin" / "lb-hook").exists()
    assert _pids_on(m.backend) == old


def test_an_unrecognised_setup_is_updated_but_not_restarted(machine):
    m = machine
    m.start_backend()
    old = _pids_on(m.backend)
    m.autostart.unlink()  # this machine starts Lumbergh some other way
    _commit(m.seed, "README.md", "x\n", "docs")
    _git(m.seed, "push", "-q", "origin", "HEAD:main")

    r = _run(m)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "Restart Lumbergh yourself" in r.stdout
    assert _pids_on(m.backend) == old
    assert _git(m.repo, "rev-parse", "HEAD") == _git(m.seed, "rev-parse", "HEAD")


def test_an_autostart_for_another_checkout_is_not_trusted(machine):
    m = machine
    m.start_backend()
    old = _pids_on(m.backend)
    m.autostart.write_text(m.autostart.read_text().replace("repos/lumbergh", "projects/lumbergh"))
    r = _run(m)
    assert "Restart Lumbergh yourself" in r.stdout
    assert _pids_on(m.backend) == old


def test_a_package_change_stops_before_building_or_restarting(machine):
    m = machine
    m.start_backend()
    old = _pids_on(m.backend)
    _commit(m.seed, "backend/uv.lock", "lock v2\n", "bump a package")
    _git(m.seed, "push", "-q", "origin", "HEAD:main")

    r = _run(m)
    assert r.returncode == 1
    assert "packages changed" in r.stderr
    assert not (m.tmp / "npm").exists()
    assert _pids_on(m.backend) == old


def test_a_diverged_branch_stops_with_nothing_done(machine):
    m = machine
    _commit(m.repo, "local.txt", "mine\n", "a local commit")
    _commit(m.seed, "README.md", "x\n", "upstream")
    _git(m.seed, "push", "-q", "origin", "HEAD:main")

    r = _run(m)
    assert r.returncode == 1
    assert "refused" in r.stderr
    assert not (m.tmp / "npm").exists()


def test_the_laptops_autostart_form_is_recognised(machine):
    # The laptop's autostart reads CHECKOUT="${LUMBERGH_CHECKOUT:-$HOME/repos/lumbergh}";
    # lb-update did not see through the ${...:-default} and never restarted (2026-12-10).
    # Its port comes the same way (PORT="${LUMBERGH_PORT:-...}"), and it is a single
    # exec with no supervising loop, so lb-update itself must start it again.
    m = machine
    m.autostart.write_text(
        f'PORT="${{LUMBERGH_PORT:-{m.port}}}"\n'
        + m.autostart.read_text().replace(
            'CHECKOUT="$HOME/repos/lumbergh"',
            'CHECKOUT="${LUMBERGH_CHECKOUT:-$HOME/repos/lumbergh}"',
        )
    )
    m.start_backend()
    old = _pids_on(m.backend)
    m.env.pop("LUMBERGH_PORT")
    r = _run(m)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "back on" in r.stdout
    assert not set(old) & set(_pids_on(m.backend))
