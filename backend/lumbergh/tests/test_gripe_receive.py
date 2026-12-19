"""local/lb-gripe-receive files one gripe from an untrusted tar, or refuses it whole."""

import io
import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "local" / "lb-gripe-receive"
GID = "20261217-120000-ab12"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


def _doc(**over):
    doc = {"version": 1, "id": GID, "note": "the button is too small", "attachments": []}
    doc.update(over)
    return json.dumps(doc).encode()


def _tar(entries):
    """entries: (name, bytes) for files, or (name, TarInfo-tweak callable)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, body in entries:
            info = tarfile.TarInfo(name)
            if callable(body):
                body(info)
                tar.addfile(info)
            else:
                info.size = len(body)
                tar.addfile(info, io.BytesIO(body))
    return buf.getvalue()


def _run(data, inbox, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--inbox", str(inbox), *args],
        input=data,
        capture_output=True,
        timeout=30,
        check=False,
    )


@pytest.fixture
def inbox(tmp_path):
    return tmp_path / "lb-inbox" / "gripes"


def _only_refused(r, inbox):
    assert r.returncode == 1, r.stdout
    assert b"refused" in r.stderr
    assert not inbox.exists() or not any(inbox.iterdir())


def test_a_good_gripe_is_filed_whole(inbox):
    data = _tar([(f"{GID}/gripe.json", _doc(attachments=["img-1.png"])), (f"{GID}/img-1.png", PNG)])
    r = _run(data, inbox)
    assert r.returncode == 0, r.stderr
    assert r.stdout.decode().strip() == f"stored {GID}"
    assert sorted(p.name for p in (inbox / GID).iterdir()) == ["gripe.json", "img-1.png"]
    assert oct((inbox / GID / "gripe.json").stat().st_mode & 0o777) == "0o600"
    assert not any((inbox.parent / ".incoming").iterdir())  # nothing half-done left


def test_sending_the_same_gripe_again_is_fine(inbox):
    data = _tar([(f"{GID}/gripe.json", _doc())])
    assert _run(data, inbox).returncode == 0
    assert _run(data, inbox).returncode == 0
    assert [p.name for p in inbox.iterdir()] == [GID]


@pytest.mark.parametrize(
    "entries",
    [
        [(f"{GID}/../escape.json", _doc())],
        [("/etc/gripe.json", _doc())],
        [(f"{GID}/gripe.json", _doc()), (f"{GID}/notes.sh", b"echo hi")],
        [(f"{GID}/gripe.json", _doc()), (f"{GID}/sub/img-1.png", PNG)],
        [(f"{GID}/gripe.json", _doc()), ("20261217-120000-ffff/gripe.json", _doc())],
        [("not-an-id/gripe.json", _doc(id="not-an-id"))],
        [(f"{GID}/img-1.png", PNG)],  # no gripe.json
    ],
    ids=["dotdot", "absolute", "extra-file", "nested", "two-ids", "bad-id", "no-json"],
)
def test_unexpected_names_are_refused(entries, inbox):
    _only_refused(_run(_tar(entries), inbox), inbox)


def _symlink(info):
    info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"


def _hardlink(info):
    info.type, info.linkname = tarfile.LNKTYPE, f"{GID}/gripe.json"


def _device(info):
    info.type = tarfile.CHRTYPE


@pytest.mark.parametrize(
    "tweak", [_symlink, _hardlink, _device], ids=["symlink", "hardlink", "device"]
)
def test_links_and_devices_are_refused(tweak, inbox):
    data = _tar(
        [(f"{GID}/gripe.json", _doc(attachments=["img-1.png"])), (f"{GID}/img-1.png", tweak)]
    )
    _only_refused(_run(data, inbox), inbox)


@pytest.mark.parametrize(
    "doc",
    [
        b"{not json",
        _doc(version=2),
        _doc(id="20261217-120000-ffff"),
        _doc(note=None),
        _doc(note="x" * 5001),
        _doc(attachments=["img-1.png"]),  # listed, not sent
    ],
    ids=["not-json", "version", "id-mismatch", "no-note", "long-note", "missing-image"],
)
def test_a_bad_gripe_json_is_refused(doc, inbox):
    _only_refused(_run(_tar([(f"{GID}/gripe.json", doc)]), inbox), inbox)


def test_an_image_must_be_what_its_name_says(inbox):
    data = _tar(
        [
            (f"{GID}/gripe.json", _doc(attachments=["img-1.png"])),
            (f"{GID}/img-1.png", b"#!/bin/sh\necho not a picture\n"),
        ]
    )
    _only_refused(_run(data, inbox), inbox)


def test_oversize_input_is_refused_without_reading_it_all(inbox):
    big = os.urandom(1024) * (61 * 1024)  # 61 MB of noise, over the 60 MB cap
    _only_refused(_run(big, inbox), inbox)


def test_an_oversize_image_is_refused(inbox):
    data = _tar(
        [
            (f"{GID}/gripe.json", _doc(attachments=["img-1.png"])),
            (f"{GID}/img-1.png", PNG + b"\0" * (10 * 1024 * 1024)),
        ]
    )
    _only_refused(_run(data, inbox), inbox)


def test_not_a_tar_is_refused(inbox):
    _only_refused(_run(b"hello, this is not a tar", inbox), inbox)


def test_a_full_inbox_says_busy_and_keeps_nothing(inbox):
    inbox.mkdir(parents=True)
    for n in range(20):
        (inbox / f"20261217-1200{n:02d}-0000").mkdir()
    (inbox.parent / "tickets").mkdir()
    (inbox.parent / "tickets" / "20261217-120000-0000.md").write_text("# done [S]\n")
    data = _tar([(f"{GID}/gripe.json", _doc())])
    assert _run(data, inbox).returncode == 0  # 19 waiting: room for one more
    r = _run(_tar([("20261217-130000-0001/gripe.json", _doc(id="20261217-130000-0001"))]), inbox)
    assert r.returncode == 3
    assert b"busy" in r.stderr
    assert not (inbox / "20261217-130000-0001").exists()


def test_deeply_nested_json_is_refused_not_a_crash(inbox):
    doc = b"[" * 30000 + b"]" * 30000  # under the size cap, far past the depth limit
    r = _run(_tar([(f"{GID}/gripe.json", doc)]), inbox)
    _only_refused(r, inbox)
    assert b"Traceback" not in r.stderr


def test_an_id_with_non_ascii_digits_is_refused(inbox):
    odd = "٢٠٢٦١٢١٧-120000-ab12"
    _only_refused(_run(_tar([(f"{odd}/gripe.json", _doc(id=odd))]), inbox), inbox)


def test_only_one_receiver_at_a_time(inbox):
    import fcntl

    inbox.parent.mkdir(parents=True)
    with open(inbox.parent / ".receive.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        r = _run(_tar([(f"{GID}/gripe.json", _doc())]), inbox)
    assert r.returncode == 3
    assert b"busy" in r.stderr
    assert not inbox.exists() or not any(inbox.iterdir())


def test_who_sent_it_is_said_by_the_forced_command_not_by_the_gripe(inbox):
    good = _tar([(f"{GID}/gripe.json", _doc(host="desktop"))])
    assert _run(good, inbox, "--from", "laptop-fedora").returncode == 0
    doc = json.loads((inbox / GID / "gripe.json").read_text())
    assert (doc["host"], doc["note"]) == ("laptop-fedora", "the button is too small")
    for name in ("somewhere", "laptop-", "laptop-A B", "laptop-" + "x" * 13):
        assert _run(good, inbox, "--from", name).returncode == 2
    assert _run(good, inbox, "--from").returncode == 2


def test_a_flood_from_the_laptop_is_told_to_wait(inbox):
    tickets = inbox.parent / "tickets"
    tickets.mkdir(parents=True)
    for n in range(30):
        gid = f"20261217-1200{n:02d}-ab12"
        (inbox / gid).mkdir(parents=True)
        (tickets / f"{gid}.md").write_text("# done\n")
    r = _run(
        _tar([("20261218-120000-ab12/gripe.json", _doc(id="20261218-120000-ab12"))]),
        inbox,
        "--from",
        "laptop",
    )
    assert (r.returncode, b"within the hour" in r.stderr) == (3, True)
    # His own, on the desktop, is not slowed down.
    r = _run(_tar([("20261218-120001-ab12/gripe.json", _doc(id="20261218-120001-ab12"))]), inbox)
    assert r.returncode == 0


def test_only_what_a_gripe_has_is_kept_from_the_laptop(inbox):
    """Extra fields could grow the file past what a later reader looks at."""
    doc = _doc(x=[0] * 20_000, page="p" * 5000, host="desktop", created_at=5)
    assert _run(_tar([(f"{GID}/gripe.json", doc)]), inbox, "--from", "laptop-wsl").returncode == 0
    kept = json.loads((inbox / GID / "gripe.json").read_text())
    assert set(kept) == {"version", "id", "note", "attachments", "page", "host"}
    assert (len(kept["page"]), kept["host"]) == (300, "laptop-wsl")


def test_a_laptop_that_connects_and_says_nothing_holds_up_nobody_here(inbox):
    silent = subprocess.Popen(
        [sys.executable, str(SCRIPT), "--inbox", str(inbox), "--from", "laptop"],
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        lock = inbox.parent / ".receive-laptop.lock"
        for _ in range(100):
            if lock.exists():
                break
            time.sleep(0.05)
        good = _tar([(f"{GID}/gripe.json", _doc())])
        for _ in range(100):  # its own next one waits for it
            if _run(good, inbox, "--from", "laptop").returncode == 3:
                break
        else:
            raise AssertionError("the silent one never held its lock")
        assert _run(good, inbox).returncode == 0  # the desktop's own goes through
    finally:
        silent.kill()
        silent.wait()


def test_it_ends_by_itself(inbox, tmp_path):
    text = SCRIPT.read_text()
    assert "MAX_SECONDS = 900" in text
    quick = tmp_path / "receive"
    quick.write_text(text.replace("MAX_SECONDS = 900", "MAX_SECONDS = 1"))
    with subprocess.Popen(
        [sys.executable, str(quick), "--inbox", str(inbox), "--from", "laptop"],
        stdin=subprocess.PIPE,
    ) as p:
        assert p.wait(timeout=10) != 0


def test_a_laptop_cannot_use_up_the_desktops_own_room(inbox):
    for n in range(10):
        gid = f"20261217-1300{n:02d}-ab12"
        data = _tar([(f"{gid}/gripe.json", _doc(id=gid))])
        assert _run(data, inbox, "--from", "laptop").returncode == 0
    good = _tar([(f"{GID}/gripe.json", _doc())])
    assert _run(good, inbox, "--from", "laptop").returncode == 3
    assert _run(good, inbox).returncode == 0


def test_a_broken_character_does_not_travel_on(inbox):
    doc = json.dumps({**json.loads(_doc()), "note": "x\ud800y"}).encode()
    assert _run(_tar([(f"{GID}/gripe.json", doc)]), inbox, "--from", "laptop").returncode == 0
    assert json.loads((inbox / GID / "gripe.json").read_text())["note"] == "x?y"
