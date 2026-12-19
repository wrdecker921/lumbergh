"""local/lb-gripe-key: one line in authorized_keys that can do one thing."""

import base64
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "local" / "lb-gripe-key"
BLOB = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + b"k" * 32
PUB = f"ssh-ed25519 {base64.b64encode(BLOB).decode()} me@laptop"
OTHER = "ssh-rsa AAAAB3 somebody-else"


@pytest.fixture
def keys(tmp_path):
    return tmp_path / "ssh" / "authorized_keys"


def _run(keys, *args, text=""):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        input=text,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "LB_AUTHORIZED_KEYS": str(keys),
            "LB_HOST_KEY": str(keys.parent.parent / "host.pub"),
            "PATH": f"{keys.parent.parent}:{os.environ['PATH']}",
        },
        timeout=20,
        check=False,
    )


def test_add_writes_one_line_that_can_do_one_thing(keys):
    keys.parent.mkdir()
    keys.write_text(OTHER + "\n")
    r = _run(keys, "add", "fedora", text=PUB + "\n")
    assert r.returncode == 0, r.stderr
    kept, line = keys.read_text().splitlines()
    assert kept == OTHER
    options = line.split(" ssh-ed25519 ")[0]
    assert options.startswith('from="100.64.0.0/10,fd7a:115c:a1e0::/48",restrict,command="')
    assert options.endswith('lb-gripe-receive --from laptop-fedora"')
    assert "me@laptop" not in line  # the comment is ours, not the sender's
    assert keys.stat().st_mode & 0o777 == 0o600
    _run(keys, "add", "fedora", text=PUB)  # again: replaced, not doubled
    assert len(keys.read_text().splitlines()) == 2
    assert _run(keys, "show").stdout.splitlines()[0] == line
    # The old install's key lives beside it until he takes that one out.
    _run(keys, "add", "wsl", text=PUB.replace("me@laptop", "x"))
    assert len(keys.read_text().splitlines()) == 3
    assert _run(keys, "remove", "wsl").returncode == 0
    assert keys.read_text().splitlines()[1:] == [line]
    assert _run(keys, "remove", "wsl").returncode == 1
    assert _run(keys, "remove", "fedora").returncode == 0
    assert keys.read_text() == OTHER + "\n"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n",
        PUB + "\n" + PUB,
        f'command="sh" {PUB}',
        "ssh-rsa AAAAB3NzaC1yc2E x",
        PUB.replace("ssh-ed25519 A", "ssh-ed25519 B"),
        PUB + "\r\nssh-ed25519 AAAA x",
    ],
    ids=["nothing", "private", "two", "options", "other-kind", "broken", "smuggled-line"],
)
def test_anything_but_one_public_key_changes_nothing(keys, text):
    r = _run(keys, "add", "fedora", text=text)
    assert r.returncode == 1
    assert "nothing changed" in r.stderr
    assert not keys.exists()


def test_it_prints_what_to_paste_on_the_laptop(keys, tmp_path):
    (tmp_path / "tailscale").write_text("#!/bin/sh\necho 100.64.0.9\n")
    (tmp_path / "tailscale").chmod(0o755)
    assert "Still missing" in _run(keys, "add", "fedora", text=PUB).stdout  # no host key yet
    (tmp_path / "host.pub").write_text("ssh-ed25519 AAAAhost root@some-name\n")
    said = _run(keys, "show").stdout
    assert '@100.64.0.9"]}' in said
    assert "echo '100.64.0.9 ssh-ed25519 AAAAhost' > ~/.config/lumbergh/gripe_known_hosts" in said
    assert "some-name" not in said


@pytest.mark.parametrize("args", [[], ["add"], ["add", "A B"], ["add", "x;y"], ["remove"], ["x"]])
def test_odd_calls_change_nothing(keys, args):
    assert _run(keys, *args, text=PUB).returncode == 2
    assert not keys.exists()
