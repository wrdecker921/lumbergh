"""Gripes: a quick complaint about Lumbergh, sent from wherever it was noticed to the
machine where Lumbergh is worked on (see LOCAL-SETUP.md, "Gripe button").

A gripe is a short note plus up to five pictures. It is saved first, in
``CONFIG_DIR/gripes/outbox/<id>/`` as ``gripe.json`` (version 1) and ``img-<n>.<ext>``, then
sent, and moved to ``sent/`` once the other end has it. Sending is a tar of that folder
piped into ``local/lb-gripe-receive`` (the same checks both ways):
  - mode "local": run here, filing into this machine's inbox;
  - mode "ssh": over ssh with a dedicated key, whose forced command on the other machine
    is that receiver.
Unsent gripes are retried with the next gripe, at start, and every RETRY_SECONDS. One the
receiver refuses (exit 1: it got there, but failed a check) is moved to ``refused/`` with
the reason, so it cannot hold up the ones behind it.

On only where the workstation switch says desktop (lumbergh.workstation) and
``CONFIG_DIR/gripe.json`` exists; everything about gripes asks ``config()`` first. Only
what the user typed or picked is sent, plus the page, the Lumbergh commit and the time.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import secrets
import shutil
import subprocess
import tarfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from lumbergh import workstation
from lumbergh.constants import CONFIG_DIR

logger = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[2]
RECEIVER = REPO / "local" / "lb-gripe-receive"
MAX_IMAGES = 5
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_NOTE = 5000
SEND_TIMEOUT = 60
RETRY_SECONDS = 15 * 60
SENT_KEEP_DAYS = 30
_KINDS = {"png": b"\x89PNG\r\n\x1a\n", "jpg": b"\xff\xd8\xff"}

_send_lock = threading.Lock()
_commit: list[str] = []


class GripeError(Exception):
    pass


def _dir() -> Path:
    return CONFIG_DIR / "gripes"


def outbox() -> Path:
    return _dir() / "outbox"


def sent_dir() -> Path:
    return _dir() / "sent"


def refused_dir() -> Path:
    return _dir() / "refused"


def config() -> dict | None:
    """This machine's gripe settings, or None: not the desktop, no file, or not usable.
    None switches off the whole gripe system, its endpoints included."""
    if not workstation.is_desktop():
        return None
    try:
        cfg = json.loads((CONFIG_DIR / "gripe.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict) or not isinstance(cfg.get("key", ""), str):
        return None
    if cfg.get("mode") == "local" and isinstance(cfg.get("inbox"), str):
        return cfg
    targets = cfg.get("targets", [cfg["target"]] if isinstance(cfg.get("target"), str) else [])
    if (
        cfg.get("mode") == "ssh"
        and isinstance(targets, list)
        and targets
        and all(isinstance(t, str) and t for t in targets)
    ):
        return {**cfg, "targets": targets}
    logger.warning("gripe.json is not a usable gripe config; the gripe button stays off")
    return None


def image_kind(data: bytes) -> str | None:
    """png / jpg / webp by content, never by name; None for anything else."""
    for kind, magic in _KINDS.items():
        if data.startswith(magic):
            return kind
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def lumbergh_commit() -> str | None:
    if not _commit:
        r = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        _commit.append(r.stdout.strip() if r.returncode == 0 else "")
    return _commit[0] or None


def _new_id() -> str:
    return datetime.now(tz=UTC).strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)


def save(note: str, page: str | None, images: list[bytes], cfg: dict) -> str:
    """Write one gripe to the outbox; returns its id. Raises GripeError on bad input."""
    note = note.strip()
    if not note and not images:
        raise GripeError("say what bugged you, or add a picture")
    if len(note) > MAX_NOTE:
        raise GripeError(f"keep the note under {MAX_NOTE} characters")
    if len(images) > MAX_IMAGES:
        raise GripeError(f"at most {MAX_IMAGES} pictures")
    names = []
    for n, data in enumerate(images, start=1):
        if len(data) > MAX_IMAGE_BYTES:
            raise GripeError(f"picture {n} is over {MAX_IMAGE_BYTES // (1024 * 1024)} MB")
        kind = image_kind(data)
        if not kind:
            raise GripeError(f"picture {n} is not a PNG, JPEG or WebP image")
        names.append(f"img-{n}.{kind}")
    gid = _new_id()
    while (outbox() / gid).exists() or (_dir() / ".writing" / gid).exists():
        gid = _new_id()  # two gripes in the same second: 1 in 65536 to need this
    doc = {
        "version": 1,
        "id": gid,
        "created_at": datetime.now(tz=UTC).isoformat(),
        "host": str(cfg.get("host_label") or ""),
        "lumbergh_commit": lumbergh_commit(),
        "page": (page or "")[:300],
        "note": note,
        "attachments": names,
    }
    staging = _dir() / ".writing" / gid
    staging.mkdir(parents=True, mode=0o700)
    (staging / "gripe.json").write_text(json.dumps(doc, indent=2) + "\n")
    for name, data in zip(names, images, strict=True):
        (staging / name).write_bytes(data)
    outbox().mkdir(parents=True, exist_ok=True, mode=0o700)
    staging.rename(outbox() / gid)  # the outbox only ever holds whole gripes
    return gid


def _tar(folder: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for f in sorted(folder.iterdir()):
            info = tarfile.TarInfo(f"{folder.name}/{f.name}")
            body = f.read_bytes()
            info.size, info.mode, info.mtime = len(body), 0o600, int(time.time())
            tar.addfile(info, io.BytesIO(body))
    return buf.getvalue()


def _commands(cfg: dict) -> list[list[str]]:
    if cfg["mode"] == "local":
        return [["python3", str(RECEIVER), "--inbox", cfg["inbox"]]]
    key = str(Path(cfg.get("key") or "~/.ssh/lb_gripe_ed25519").expanduser())
    return [
        [
            "ssh",
            "-i",
            key,
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=5",
            # A shared connection's master would hold the output open past the send.
            "-o",
            "ControlMaster=no",
            "-o",
            "ControlPath=none",
            target,
        ]
        for target in cfg["targets"]
    ]


def _send(folder: Path, cfg: dict) -> tuple[str, str]:
    """("sent", ""), ("refused", why) when the receiver turned it down, or
    ("unreachable", why) when no target could be reached."""
    data = _tar(folder)
    why = "no target"
    for cmd in _commands(cfg):
        try:
            r = subprocess.run(
                cmd, input=data, capture_output=True, timeout=SEND_TIMEOUT, check=False
            )
        except (OSError, subprocess.SubprocessError) as e:
            why = str(e)
            logger.info("gripe %s not sent via %s: %s", folder.name, cmd[-1], why)
            continue
        if r.returncode == 0:
            return "sent", ""
        said = (r.stderr or r.stdout).decode(errors="replace").strip()
        why = said[:300]
        # ssh may print a warning of its own first.
        refusal = next((ln for ln in said.splitlines() if ln.startswith("refused:")), None)
        if r.returncode == 1 and refusal:  # it got there: final answer
            why = refusal[:300]
            logger.warning("gripe %s refused by the receiver: %s", folder.name, why)
            return "refused", why
        logger.info("gripe %s not sent via %s: %s", folder.name, cmd[-1], why)
    return "unreachable", why


def _move(folder: Path, to: Path) -> None:
    to.mkdir(parents=True, exist_ok=True, mode=0o700)
    shutil.rmtree(to / folder.name, ignore_errors=True)
    folder.rename(to / folder.name)


def send_pending() -> dict[str, list[str]]:
    """Try every unsent gripe once; returns {"sent": [...], "waiting": [...],
    "refused": [...]}."""
    cfg = config()
    done: dict[str, list[str]] = {"sent": [], "waiting": [], "refused": []}
    if not cfg or not outbox().is_dir():
        return done
    with _send_lock:
        reachable = True
        for folder in sorted(p for p in outbox().iterdir() if p.is_dir()):
            # Once the other end can't be reached, don't wait out every timeout again
            # for each gripe behind it.
            outcome, why = _send(folder, cfg) if reachable else ("unreachable", "")
            if outcome == "sent":
                _move(folder, sent_dir())
                done["sent"].append(folder.name)
            elif outcome == "refused":
                (folder / "refused.txt").write_text(why + "\n")
                _move(folder, refused_dir())
                done["refused"].append(folder.name)
            else:
                reachable = False
                done["waiting"].append(folder.name)
        _prune_sent()
    return done


def _prune_sent() -> None:
    if not sent_dir().is_dir():
        return
    cutoff = time.time() - SENT_KEEP_DAYS * 86400
    for folder in sent_dir().iterdir():
        try:
            if folder.stat().st_mtime < cutoff:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            continue


def pending() -> int:
    return sum(1 for p in outbox().iterdir() if p.is_dir()) if outbox().is_dir() else 0


def _look_for_usage() -> None:
    """Let the usage log see how far the gripes are, also when no page is open."""
    from lumbergh.routers.gripe import look

    look()


async def retry_loop() -> None:
    """Send what is waiting now, then every RETRY_SECONDS (off the event loop)."""
    while True:
        try:
            if config() and pending():
                await asyncio.to_thread(send_pending)
            await asyncio.to_thread(_look_for_usage)
        except Exception:
            logger.warning("gripe retry failed", exc_info=True)
        await asyncio.sleep(RETRY_SECONDS)
