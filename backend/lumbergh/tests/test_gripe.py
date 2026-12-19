"""The gripe button: saved first, then sent; kept and retried when the other end is away."""

import json
import os
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumbergh import gripe
from lumbergh.routers import gripe as gripe_router

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\0" * 32


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "config"
    d.mkdir()
    monkeypatch.setattr(gripe, "CONFIG_DIR", d)
    return d


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(gripe_router.router)
    return TestClient(app)


def _config(data_dir, **cfg):
    (data_dir / "gripe.json").write_text(json.dumps(cfg))


@pytest.fixture
def local(data_dir, tmp_path):
    inbox = tmp_path / "lb-inbox" / "gripes"
    _config(data_dir, mode="local", inbox=str(inbox), host_label="desktop")
    return inbox


@pytest.fixture
def fake_ssh(data_dir, tmp_path, monkeypatch):
    """An `ssh` on PATH that pipes into the real receiver (as the forced command would),
    or fails while `down` exists. Logs each call's arguments."""
    inbox = tmp_path / "far" / "gripes"
    down = tmp_path / "down"
    log = tmp_path / "ssh.log"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    ssh = bindir / "ssh"
    ssh.write_text(
        f'#!/bin/sh\necho "$@" >> {log}\n'
        f'[ -e {down} ] && {{ echo "ssh: connect to host: Connection timed out" >&2; exit 255; }}\n'
        f"exec {sys.executable} {gripe.RECEIVER} --inbox {inbox}\n"
    )
    ssh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    _config(data_dir, mode="ssh", target="me@desktop", host_label="laptop")
    return {"inbox": inbox, "down": down, "log": log}


def _post(client, note="the tabs are too dark", images=(), page="/session/x?tab=prs"):
    files = [("images", (f"whatever-{i}.bin", body, "image/png")) for i, body in enumerate(images)]
    return client.post("/api/gripe", data={"note": note, "page": page}, files=files or None)


def test_no_config_means_no_button(client, data_dir):
    assert client.get("/api/gripe").json() == {"enabled": False, "pending": 0}
    assert _post(client).status_code == 404
    assert not (data_dir / "gripes").exists()


def test_an_unusable_config_also_means_no_button(client, data_dir):
    _config(data_dir, mode="ssh")  # no target
    assert client.get("/api/gripe").json()["enabled"] is False


def test_a_local_gripe_lands_in_the_inbox_with_its_pictures(client, local, data_dir):
    r = _post(client, images=[PNG, JPG])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sent"] is True
    assert body["waiting"] == 0
    filed = local / body["id"]
    doc = json.loads((filed / "gripe.json").read_text())
    assert doc["version"] == 1
    assert doc["note"] == "the tabs are too dark"
    assert doc["page"] == "/session/x?tab=prs"
    assert doc["host"] == "desktop"
    assert doc["attachments"] == ["img-1.png", "img-2.jpg"]  # named by content, not upload
    assert (filed / "img-2.jpg").read_bytes() == JPG
    assert (data_dir / "gripes" / "sent" / body["id"]).is_dir()
    assert client.get("/api/gripe").json() == {"enabled": True, "pending": 0}


@pytest.mark.parametrize(
    ("note", "images", "said"),
    [
        ("", [], "say what bugged you"),
        ("x" * 5001, [], "under 5000"),
        ("hi", [b"<svg onload=alert(1)>"], "not a PNG"),
        ("hi", [PNG] * 6, "at most 5"),
        ("hi", [PNG + b"\0" * (10 * 1024 * 1024)], "over 10 MB"),
    ],
    ids=["empty", "long", "not-an-image", "too-many", "too-big"],
)
def test_bad_input_is_refused_and_nothing_is_kept(client, local, data_dir, note, images, said):
    r = _post(client, note=note, images=images)
    assert r.status_code == 400
    assert said in r.json()["detail"]
    assert not (data_dir / "gripes" / "outbox").exists()
    assert not local.exists()


def test_over_ssh_it_uses_the_key_and_short_timeouts(client, fake_ssh):
    r = _post(client)
    assert r.json()["sent"] is True
    args = fake_ssh["log"].read_text().split()
    assert args[args.index("-i") + 1].endswith("/.ssh/lb_gripe_ed25519")
    assert "BatchMode=yes" in args
    assert "ConnectTimeout=5" in args
    assert args[-1] == "me@desktop"
    assert (fake_ssh["inbox"] / r.json()["id"] / "gripe.json").is_file()


def test_when_the_desktop_is_away_the_gripe_waits_and_is_sent_later(client, fake_ssh):
    fake_ssh["down"].touch()
    first = _post(client).json()
    second = _post(client, note="and the font").json()
    assert (first["sent"], second["sent"]) == (False, False)
    assert second["waiting"] == 2
    # Down: the second gripe did not wait out the timeout behind the first.
    assert len(fake_ssh["log"].read_text().splitlines()) == 1 + 1
    assert client.get("/api/gripe").json()["pending"] == 2

    fake_ssh["down"].unlink()
    done = gripe.send_pending()
    assert sorted(done["sent"]) == sorted([first["id"], second["id"]])
    assert done["waiting"] == []
    assert sorted(p.name for p in fake_ssh["inbox"].iterdir()) == sorted(done["sent"])


def test_a_second_target_is_tried_when_the_first_fails(client, data_dir, fake_ssh):
    ssh = Path(fake_ssh["log"]).parent / "bin" / "ssh"
    ssh.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> {fake_ssh["log"]}\n'
        'case "$*" in *first-host*) exit 255;; esac\n'
        f"exec {sys.executable} {gripe.RECEIVER} --inbox {fake_ssh['inbox']}\n"
    )
    _config(data_dir, mode="ssh", targets=["me@first-host", "me@second-host"])
    assert _post(client).json()["sent"] is True
    assert [line.split()[-1] for line in fake_ssh["log"].read_text().splitlines()] == [
        "me@first-host",
        "me@second-host",
    ]


def test_the_receiver_refusing_counts_as_not_sent(client, data_dir, tmp_path, monkeypatch):
    _config(data_dir, mode="local", inbox=str(tmp_path / "inbox"))
    monkeypatch.setattr(gripe, "RECEIVER", tmp_path / "missing-receiver")
    assert _post(client).json()["sent"] is False
    assert gripe.pending() == 1


@pytest.mark.parametrize(
    "cfg",
    [
        {"mode": "ssh", "targets": "me@desktop"},
        {"mode": "ssh", "targets": [""]},
        {"mode": "ssh", "target": "me@desktop", "key": 5},
        {"mode": "carrier-pigeon"},
        ["mode", "local"],
    ],
    ids=["targets-string", "empty-target", "key-not-text", "unknown-mode", "not-an-object"],
)
def test_a_malformed_config_turns_the_button_off(client, data_dir, cfg):
    (data_dir / "gripe.json").write_text(json.dumps(cfg))
    assert client.get("/api/gripe").json()["enabled"] is False


def _receiver_says(fake_ssh, code, text):
    ssh = Path(fake_ssh["log"]).parent / "bin" / "ssh"
    ssh.write_text(f"#!/bin/sh\ncat >/dev/null\necho '{text}' >&2\nexit {code}\n")


def test_a_refused_gripe_is_set_aside_and_does_not_block_the_next(client, fake_ssh, data_dir):
    _receiver_says(fake_ssh, 1, "refused: gripe.json is not a version 1 gripe with this id")
    r = _post(client)
    assert r.status_code == 422
    assert "turned it down" in r.json()["detail"]
    refused = list((data_dir / "gripes" / "refused").iterdir())
    assert len(refused) == 1
    assert "version 1" in (refused[0] / "refused.txt").read_text()
    assert gripe.pending() == 0

    fake_ssh["log"].parent.joinpath("bin", "ssh").write_text(
        f"#!/bin/sh\nexec {sys.executable} {gripe.RECEIVER} --inbox {fake_ssh['inbox']}\n"
    )
    assert _post(client).json()["sent"] is True


def test_a_busy_desktop_keeps_the_gripe_for_later(client, fake_ssh):
    _receiver_says(fake_ssh, 3, "busy: 20 gripes are still waiting for a ticket")
    body = _post(client).json()
    assert body["sent"] is False
    assert gripe.pending() == 1


@pytest.mark.usefixtures("local")
def test_a_gripe_sent_by_another_request_counts_as_sent(client, monkeypatch):
    real = gripe.send_pending

    def other_request_got_there_first():
        real()
        return {"sent": [], "waiting": [], "refused": []}

    monkeypatch.setattr(gripe, "send_pending", other_request_got_there_first)
    assert _post(client).json()["sent"] is True
