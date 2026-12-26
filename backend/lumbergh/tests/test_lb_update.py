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
VERIFY = SCRIPT.parent / "lb-ship-verify"
SIGNED_TAGS = SCRIPT.parent / "lb-signed-tags"
TAGGER = SCRIPT.parent / "lb-ship-tag"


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
    _commit(seed, "local/lb-ship-verify", VERIFY.read_text(), "lb-ship-verify")
    _commit(seed, "local/lb-signed-tags", SIGNED_TAGS.read_text(), "lb-signed-tags")
    _commit(seed, "frontend/package.json", '{"name": "f"}\n', "frontend")
    _commit(seed, "backend/uv.lock", "lock v1\n", "lock")
    _git(seed, "push", "-q", "origin", "HEAD:main")

    repo = home / "repos" / "lumbergh"
    repo.parent.mkdir(parents=True)
    _git(tmp_path, "clone", "-q", str(hub), str(repo))
    (repo / "local" / "lb-update").chmod(0o755)
    (repo / "local" / "lb-ship-verify").chmod(0o755)
    (repo / "local" / "lb-signed-tags").chmod(0o755)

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
    assert "diverged" in r.stderr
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


# -- signed ships -------------------------------------------------------------------------


def _key(tmp, name):
    path = tmp / name
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(path)], check=True
    )
    return path


def _ship(m, key, *, tag=None, commit="HEAD"):
    """Stamp seed's commit as a ship with `key` (lb-ship-tag's command), push branch and tag."""
    name = tag or f"ship/2026-12-25-{len(_git(m.seed, 'tag', '-l', 'ship/*').split()) + 1}"
    _git(
        m.seed,
        "-c", "user.email=t@t", "-c", "user.name=t", "-c", "gpg.format=ssh",
        "-c", f"user.signingkey={key}",
        "tag", "-s", name, "-m", "ship", commit,
    )  # fmt: skip
    _git(m.seed, "push", "-q", "origin", "HEAD:main", f"refs/tags/{name}")
    return name


@pytest.fixture
def signed(machine):
    """The laptop trusts one ship key, placed by hand outside the checkout."""
    m = machine
    m.ship_key = _key(m.tmp, "ship")
    m.other_key = _key(m.tmp, "impostor")
    signers = m.home / ".config" / "lumbergh" / "ship-signers"
    signers.write_text(
        f'lumbergh-ship namespaces="git" {(m.ship_key.with_suffix(".pub")).read_text()}'
    )
    return m


def _head(m):
    return _git(m.repo, "rev-parse", "HEAD")


def test_it_moves_to_a_signed_ship(signed):
    m = signed
    _commit(m.seed, "README.md", "v2\n", "a change")
    _ship(m, m.ship_key)
    r = _run(m)
    assert r.returncode == 0, r.stderr + r.stdout
    assert _head(m) == _git(m.seed, "rev-parse", "HEAD")
    assert "signed ship: ship/2026-12-25-1" in r.stdout


def test_an_unsigned_tip_is_not_taken(signed):
    m = signed
    _commit(m.seed, "README.md", "v2\n", "shipped")
    _ship(m, m.ship_key)
    shipped = _git(m.seed, "rev-parse", "HEAD")
    _commit(m.seed, "README.md", "v3\n", "pushed but never stamped")
    _git(m.seed, "push", "-q", "origin", "HEAD:main")
    r = _run(m)
    assert r.returncode == 0, r.stderr + r.stdout
    assert _head(m) == shipped
    assert "ahead of the newest signed ship" in r.stderr


def test_nothing_signed_means_nothing_moves(signed):
    m = signed
    before = _head(m)
    _commit(m.seed, "README.md", "v2\n", "pushed, not shipped")
    _git(m.seed, "push", "-q", "origin", "HEAD:main")
    r = _run(m)
    assert r.returncode == 0, r.stderr + r.stdout
    assert _head(m) == before
    assert "already up to date" in r.stdout
    assert not (m.tmp / "npm").exists() or "run build" in (m.tmp / "npm").read_text()


def test_a_ship_signed_with_another_key_is_refused(signed):
    m = signed
    before = _head(m)
    _commit(m.seed, "README.md", "evil\n", "not ours")
    _ship(m, m.other_key)
    r = _run(m)
    assert _head(m) == before
    assert "does not match the trusted key" in r.stderr


def test_a_lightweight_tag_is_not_a_ship(signed):
    m = signed
    before = _head(m)
    _commit(m.seed, "README.md", "x\n", "tagged without a signature")
    _git(m.seed, "tag", "ship/2026-12-25-9")
    _git(m.seed, "push", "-q", "origin", "HEAD:main", "refs/tags/ship/2026-12-25-9")
    _run(m)
    assert _head(m) == before


def test_a_signature_moved_onto_other_code_is_refused(signed):
    m = signed
    before = _head(m)
    _commit(m.seed, "README.md", "real\n", "the real ship")
    name = _ship(m, m.ship_key)
    real = _git(m.seed, "rev-parse", "HEAD")
    # Copy the real, signed tag object, but point it at different code.
    _git(m.seed, "reset", "-q", "--hard", before)
    _commit(m.seed, "README.md", "evil\n", "swapped in")
    evil = _git(m.seed, "rev-parse", "HEAD")
    raw = _git(m.seed, "cat-file", "tag", name).replace(real, evil) + "\n"
    forged = subprocess.run(
        ["git", "-C", str(m.seed), "hash-object", "-t", "tag", "-w", "--stdin"],
        input=raw, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    _git(m.seed, "tag", "-f", name, forged)
    _git(m.seed, "push", "-q", "-f", "origin", "HEAD:main", f"+refs/tags/{name}")
    r = _run(m)
    assert _head(m) == before
    assert "does not match the trusted key" in r.stderr


def test_an_older_signed_ship_never_rolls_back(signed):
    m = signed
    old = _head(m)
    _ship(m, m.ship_key, commit=old)  # a real ship, of what already runs
    _commit(m.seed, "README.md", "v2\n", "newer")
    _ship(m, m.ship_key)
    assert _run(m).returncode == 0
    newer = _head(m)
    assert newer != old
    # The branch is put back on the old ship (force-push): nothing moves back.
    _git(m.seed, "reset", "-q", "--hard", old)
    _git(m.seed, "push", "-q", "-f", "origin", "HEAD:main")
    r = _run(m)
    assert _head(m) == newer
    assert r.returncode == 0, r.stderr + r.stdout


def test_verified_refuses_without_a_trusted_file(machine):
    m = machine
    _commit(m.seed, "README.md", "v2\n", "a change")
    _git(m.seed, "push", "-q", "origin", "HEAD:main")
    before = _head(m)
    r = _run(m, "--verified")
    assert r.returncode == 1
    assert "needs a trusted ship key" in r.stderr
    assert _head(m) == before


def test_without_a_trusted_file_it_pulls_but_says_ships_are_not_verified(machine):
    m = machine
    _commit(m.seed, "README.md", "v2\n", "a change")
    _git(m.seed, "push", "-q", "origin", "HEAD:main")
    r = _run(m)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "NOT verified" in r.stderr
    assert _head(m) == _git(m.seed, "rev-parse", "HEAD")


def test_a_failed_build_goes_back_to_the_old_version(signed):
    m = signed
    before = _head(m)
    _commit(m.seed, "README.md", "v2\n", "breaks the build")
    _ship(m, m.ship_key)
    npm = m.tmp / "fakebin" / "npm"
    npm.write_text(
        f'#!/bin/sh\necho "$PWD $*" >> "{m.tmp}/npm"\n'
        f'grep -q v2 "{m.repo}/README.md" 2>/dev/null && exit 1\nexit 0\n'
    )
    r = _run(m)
    assert r.returncode == 1
    assert "did not build" in r.stderr
    assert _head(m) == before
    assert (m.tmp / "npm").read_text().count("run build") == 2  # new (failed), old again


def test_the_ship_tagger_signs_with_the_ship_key(tmp_path):
    repo = tmp_path / "r"
    _git(tmp_path, "init", "-q", str(repo))
    (repo / "local").mkdir()
    shutil.copy(TAGGER, repo / "local" / "lb-ship-tag")
    _commit(repo, "a", "a\n", "a")
    key = _key(tmp_path, "ship")
    env = {
        **os.environ,
        "LUMBERGH_SHIP_KEY": str(key),
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    out = subprocess.run(
        ["bash", str(repo / "local" / "lb-ship-tag")],
        cwd=repo, env=env, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    assert out.startswith("ship/")
    assert out.endswith("-1")
    signers = tmp_path / "signers"
    signers.write_text(f"lumbergh-ship {key.with_suffix('.pub').read_text()}")
    subprocess.run(
        ["git", "-C", str(repo), "-c", f"gpg.ssh.allowedSignersFile={signers}", "verify-tag", out],
        check=True, capture_output=True,
    )  # fmt: skip
    again = subprocess.run(
        ["bash", str(repo / "local" / "lb-ship-tag")],
        cwd=repo, env=env, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    assert again.endswith("-2")


def test_a_pgp_signed_tag_is_refused_before_git_checks_it(signed):
    m = signed
    before = _head(m)
    _commit(m.seed, "README.md", "evil\n", "pgp-signed")
    commit = _git(m.seed, "rev-parse", "HEAD")
    raw = (
        f"object {commit}\ntype commit\ntag ship/2026-12-25-7\ntagger t <t@t> 0 +0000\n\nship\n"
        "-----BEGIN PGP SIGNATURE-----\n\nAAAA\n-----END PGP SIGNATURE-----\n"
    )
    obj = subprocess.run(
        ["git", "-C", str(m.seed), "hash-object", "-t", "tag", "-w", "--stdin"],
        input=raw, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    _git(m.seed, "tag", "ship/2026-12-25-7", obj)
    _git(m.seed, "push", "-q", "origin", "HEAD:main", "refs/tags/ship/2026-12-25-7")
    r = _run(m)
    assert r.returncode == 1
    assert _head(m) == before
    assert "not signed with an SSH key" in r.stderr


def test_to_takes_only_the_approved_ship_and_packages_stop_before_moving(signed):
    m = signed
    before = _head(m)
    _commit(m.seed, "README.md", "a\n", "ship A")
    _ship(m, m.ship_key)
    a = _git(m.seed, "rev-parse", "HEAD")
    _commit(m.seed, "backend/uv.lock", "lock v2\n", "ship B bumps a package")
    _ship(m, m.ship_key)
    # Without --to the newest ship (B) is chosen, and its package change stops it unmoved.
    r = _run(m)
    assert r.returncode == 1
    assert "packages changed" in r.stderr
    assert _head(m) == before
    # With --to A, only A is taken.
    r = _run(m, "--to", a)
    assert r.returncode == 0, r.stderr + r.stdout
    assert _head(m) == a


def _fake_uv(m, code=0):
    uv = m.tmp / "fakebin" / "uv"
    uv.write_text(f'#!/bin/sh\necho "$PWD $*" >> "{m.tmp}/uv"\nexit {code}\n')
    uv.chmod(0o755)


def test_with_packages_takes_the_ship_and_installs_what_it_lists(signed):
    m = signed
    _fake_uv(m)
    _commit(m.seed, "backend/pyproject.toml", "[project]\nname='x'\n", "ship adds a dependency")
    _commit(m.seed, "frontend/package-lock.json", "{}\n", "and a frontend one")
    _ship(m, m.ship_key)
    r = _run(m)
    assert r.returncode == 1
    assert "lb-update --with-packages" in r.stderr
    r = _run(m, "--with-packages")
    assert r.returncode == 0, r.stderr + r.stdout
    assert _head(m) == _git(m.seed, "rev-parse", "HEAD")
    assert "sync" in (m.tmp / "uv").read_text()
    npm = (m.tmp / "npm").read_text()
    assert " ci" in npm
    assert "run build" in npm


def test_a_failed_install_goes_back_and_can_be_retried(signed):
    m = signed
    before = _head(m)
    _fake_uv(m, code=1)
    _commit(m.seed, "backend/pyproject.toml", "[project]\nname='x'\n", "ship adds a dependency")
    _ship(m, m.ship_key)
    r = _run(m, "--with-packages")
    assert r.returncode == 1
    assert "uv sync failed" in r.stderr
    assert _head(m) == before
    _fake_uv(m, code=0)
    r = _run(m, "--with-packages")
    assert r.returncode == 0, r.stderr + r.stdout
    assert _head(m) == _git(m.seed, "rev-parse", "HEAD")
    assert (m.tmp / "uv").read_text().count("sync") == 2


def test_to_an_approved_ship_that_vanished_does_nothing(signed):
    m = signed
    before = _head(m)
    r = _run(m, "--to", "f" * 40)
    assert r.returncode == 1
    assert "no longer a signed ship" in r.stderr
    assert _head(m) == before
    assert not (m.tmp / "npm").exists()


def test_a_github_ssh_remote_is_read_over_public_https(signed):
    m = signed
    _git(m.repo, "remote", "set-url", "origin", "git@github.com:someone/lumbergh.git")
    out = subprocess.run(
        [str(m.repo / "local" / "lb-ship-verify")],
        env={**m.env, "LB_SHIP_SHOW_URL": "1"}, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    assert out == "https://github.com/someone/lumbergh.git"


def test_an_ssh_remote_that_is_not_github_is_never_used(signed):
    m = signed
    _git(m.repo, "remote", "set-url", "origin", "git@github-personal:me/lumbergh.git")
    fake = m.tmp / "fakebin" / "ssh"
    fake.write_text(f'#!/bin/sh\necho "$@" > "{m.tmp}/ssh-args"\nexit 255\n')
    fake.chmod(0o755)
    before = _head(m)
    r = subprocess.run(
        [str(m.repo / "local" / "lb-update"), "--verified"],
        env=m.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert r.returncode == 1
    assert "no prompt is ever answered here" in r.stderr
    assert not (m.tmp / "ssh-args").exists()  # no SSH at all: no key, agent or alias
    assert _head(m) == before


def test_a_global_insteadof_cannot_turn_the_fetch_back_into_ssh(signed):
    m = signed
    _git(m.repo, "remote", "set-url", "origin", "git@github.com:someone/lumbergh.git")
    (m.home / ".gitconfig").write_text(
        '[url "git@github-personal:"]\n\tinsteadOf = git@github.com:\n'
    )
    out = subprocess.run(
        [str(m.repo / "local" / "lb-ship-verify")],
        env={**m.env, "LB_SHIP_SHOW_URL": "1"}, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    assert out == "https://github.com/someone/lumbergh.git"


def test_a_local_insteadof_to_ssh_is_refused_before_ssh_runs(signed):
    m = signed
    _git(m.repo, "remote", "set-url", "origin", "https://tok@example.invalid/me/lumbergh.git")
    _git(m.repo, "config", "url.git@github-personal:.insteadOf", "https://tok@example.invalid/")
    fake = m.tmp / "fakebin" / "ssh"
    fake.write_text(f'#!/bin/sh\necho "$@" > "{m.tmp}/ssh-args"\nexit 255\n')
    fake.chmod(0o755)
    r = subprocess.run(
        [str(m.repo / "local" / "lb-ship-verify")],
        env=m.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert r.returncode == 1
    assert not (m.tmp / "ssh-args").exists()
    assert "tok@" not in r.stderr


def test_ahead_of_the_remote_is_not_diverged(machine):
    # The machine that ships moves prod forward before it pushes; lb-update then rebuilds
    # what it has instead of calling that diverged.
    m = machine
    _commit(m.repo, "README.md", "local\n", "shipped here, not pushed yet")
    head = _head(m)
    r = _run(m)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "already up to date" in r.stdout
    assert _head(m) == head
