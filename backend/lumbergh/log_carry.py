"""Carry a laptop's logs to the desktop (QUA-313): Claude telemetry, the worklog and the
question log, run by hand on the laptop ("send what's new").

    python -m lumbergh.log_carry send             # or local/lb-logs-send
    python -m lumbergh.log_carry held             # lines held back, and why
    python -m lumbergh.log_carry release ID       # send a held line next time
    python -m lumbergh.log_carry held ID          # one held line in full, masked
    python -m lumbergh.log_carry drop ID          # never send it
    python -m lumbergh.log_carry discard          # set aside a batch the desktop refused
    python -m lumbergh.log_carry restart KIND     # send a rotated worklog/questions anew

It reads only these places (no /insights, and no session file is ever sent):

- ``CONFIG_DIR/claude-telemetry/<YYYY-MM-DD>.jsonl``, finished days only (before today,
  both by UTC and by the local clock). Every record loses its identity fields (email,
  account, organization and user ids) here, though the writer already keeps them out.
- ``~/.claude/worklog/worklog.jsonl`` and ``~/.claude/worklog/questions.jsonl``: the whole
  lines added since the last send. Each is free text, so each is decoded and every key and
  string in it checked first. Secrets: the same pinned scanner the pre-push check runs
  (betterleaks, its sha256 read from ``.githooks/pre-push``, in the same sandbox), over the
  line and each string in it; if it is missing, not the pinned build, or fails, no
  worklog or question line goes (nor any skill name), and the send says why. Customer data, checked here: an email address, nine or more digits in a row (a
  phone, card, account or social security number, however grouped), or a word from the
  laptop's own ``CONFIG_DIR/log-carry/hold-words.txt``. A flagged line is held back with its
  reason, the check that matched and where, the value masked; the rest still goes. A held
  line stays held, whatever later checks say, until it is released or dropped by hand.
  Known limits (docs/laptop-gripes.md lists them all): the scanner looks for key shapes and
  named assignments, not prose, so a password in a sentence, after a short name it does not
  know (DB_PASS=...), on a command line (--password, -p), in a Basic or plain bearer header,
  or one level down in JSON can get past it.
- ``CONFIG_DIR/session-numbers/<YYYY-MM-DD>.jsonl``, the finished days built whole. To build
  them, each send first runs session_numbers.py, which reads Claude Code's own session files
  (``~/.claude/projects/``) and keeps numbers and fixed names only, skill names among them
  (only with a hold-words list, and only if they pass it).

A path that is a link, or not a plain file in its folder, is refused. Every line sent is one
JSON object re-written in plain ASCII, under MAX_LINE. The batch goes as one tar through the
gripe door (``local/lb-gripe-receive``, the forced command of the laptop's gripe key, with a
gripe's ssh settings), at most MAX_BATCH bytes; what does not fit goes next time. Only once
the desktop says "stored <this id>" are the lines counted as sent; until then the same batch,
with the same id, is sent again, and the desktop files a known id once. A send holds a lock,
so two at once cannot file the same lines twice. Where a file changed before the last line
sent (rotated, edited), nothing of it is sent until ``restart``.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import string
import subprocess
import sys
import tarfile
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

from lumbergh import gripe
from lumbergh.constants import CONFIG_DIR

MAX_BATCH = 18 * 1024 * 1024  # under the receiver's 20 MB
MAX_LINE = 60 * 1024  # under the receiver's 64 KB a line
SEND_TIMEOUT = 60
SLOWEST = 100_000  # bytes a second, as for gripes
MAX_DAYS = 400  # telemetry days a batch, as the receiver takes
TAIL = 64  # bytes before the offset remembered, to see a file changed under it
KINDS = ("worklog", "questions")
UNRELEASABLE = ("not a JSON line", "not a JSON object", "too long", "nested too deep")
TELEMETRY_NAME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.jsonl")
# Who a telemetry record is about. The five Claude Code names, and anything named like them.
IDENTITY = frozenset(
    {"user.email", "user.account_uuid", "user.account_id", "organization.id", "user.id"}
)
IDENTITY_LIKE = re.compile(r"email|account|organi[sz]ation|^user\.", re.IGNORECASE)

# Secrets are the scanner's call (see _scan); this file checks only customer data. The
# filter leans towards holding: a line wrongly held costs one "release", a line wrongly sent
# cannot be taken back.
SCAN_TIMEOUT = 120
RULE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
SAFE_PART = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,39}")  # a field path fit to show
EMAIL = re.compile(r"[^\s@<>\"']{1,64}@[^\s@<>\"']{1,255}\.[^\s@<>\"'.]{2,63}")  # any script
# Ids and times that are not anyone's number: taken out before numbers are looked for.
NOT_A_NUMBER = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"  # a uuid
    r"|\b\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?!\d)"  # a date
    r"(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?(?!\d))?"
    r"|\b\d{8}-\d{6}-[0-9a-f]{4,8}\b"  # a gripe or batch id
)
# A phone, card, account or social security number: nine or more digits, whatever is
# around them and however they are grouped (spaces, hyphens, dots, brackets).
NUMBER = re.compile(r"(?<!\d)\d(?:[\W_]{0,4}\d){8,}(?!\d)")


class CarryError(Exception):
    pass


class ScanError(CarryError):
    """The secret check could not run: nothing at all is sent."""


NO_USAGE = "usage numbers: none new"
NO_TELEMETRY = "no Claude telemetry kept here (its settings are left as they are)"


def _home() -> Path:
    return Path.home()


def sources() -> dict[str, Path]:
    """The only places this reads."""
    return {
        "telemetry": CONFIG_DIR / "claude-telemetry",
        "worklog": _home() / ".claude" / "worklog" / "worklog.jsonl",
        "questions": _home() / ".claude" / "worklog" / "questions.jsonl",
    }


def _dir() -> Path:
    return CONFIG_DIR / "log-carry"


def _state_file() -> Path:
    return _dir() / "state.json"


def _pending() -> Path:
    return _dir() / "pending.tar"


def _pending_note() -> Path:
    return _dir() / "pending.json"


def _held_dir() -> Path:
    return _dir() / "held"


@contextlib.contextmanager
def _locked():
    _dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    with (_dir() / ".lock").open("w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise CarryError("another send is running") from None
        yield


def _named(path: Path, folder: Path) -> Path:
    """``path`` itself, refused if it is a link or not a regular file inside ``folder``."""
    if path.is_symlink() or not path.is_file() or folder.is_symlink():
        raise CarryError(f"refused: {path.name} is not a plain file in a plain folder")
    if not path.resolve().is_relative_to(folder.resolve()):
        raise CarryError(f"refused: {path.name} is outside {folder.name}")
    return path


def load_state() -> dict:
    try:
        st = json.loads(_state_file().read_text())
    except FileNotFoundError:
        st = {}  # the first send
    except (OSError, ValueError) as e:  # never a silent resend of everything
        raise CarryError(f"{_state_file()} cannot be read ({e}); nothing was sent") from None
    if not isinstance(st, dict):
        raise CarryError(f"{_state_file()} is not what this wrote; nothing was sent")
    for key, empty in (
        ("offsets", {}),
        ("tails", {}),
        ("days", []),
        ("too_big", []),
        ("derived_days", []),
    ):
        st.setdefault(key, empty)
    return st


def _write(path: Path, data: bytes | str) -> None:
    """Whole, on disk, and readable by this user only (held lines hold what was flagged)."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.chmod(0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")  # two writers never share one
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def normal(line: str) -> tuple[str | None, str | None]:
    """(the line as one plain-ASCII JSON object, None) or (None, why it cannot go)."""
    try:
        doc = json.loads(line)
    except (ValueError, RecursionError):
        return None, "not a JSON line"
    if not isinstance(doc, dict):
        return None, "not a JSON object"
    try:
        text = json.dumps(doc, ensure_ascii=True, separators=(",", ":"))
    except RecursionError:
        return None, "nested too deep"
    if len(text) > MAX_LINE:
        return None, "too long"
    return text, None


def _strings(value: object, key: str = "") -> list[tuple[str, str]]:
    """Every (key, string) in a decoded line, keys themselves included."""
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            path = f"{key}.{k}" if key else str(k)  # a secret-named parent covers what is in it
            out.append((key, str(k)))  # a key itself is in its parent
            out += _strings(v, path)
        return out
    if isinstance(value, list):
        return [s for v in value for s in _strings(v, key)]
    return [(key, value if isinstance(value, str) else str(value))]


def mask(value: str) -> str:
    """What a reason or "held" may show of a matched value: three characters at most."""
    shown = value[:3] if len(value) > 6 else value[:1]
    return shown.encode("ascii", "backslashreplace").decode() + "..."  # always printable


class Hit:
    """Why a line is held: the reason, the check that matched, where, and the value (kept
    only to mask it; never shown whole)."""

    def __init__(self, why: str, rule: str, part: str, value: str) -> None:
        self.why, self.rule, self.part, self.value = why, rule, part, value
        self.values: list[str] = []

    def __str__(self) -> str:
        where = "in the line"
        if self.part and SAFE_PART.fullmatch(self.part) and not EMAIL.search(self.part):
            where = f"in {self.part}"
        elif self.part:
            where = "in a field"
        return f"{self.why}: {self.rule} ({mask(self.value)}) {where}"


def _pairs(line: str) -> list[tuple[str, str]]:
    """(field path, text) for every key and string of a decoded line, then the raw line. A
    key itself counts as in its parent."""
    try:
        doc = json.loads(line)
    except (ValueError, RecursionError):
        doc = line
    return [*_strings(doc), ("", line)]


def check(line: str, words: list[str]) -> Hit | None:
    """The customer-data check: an email address, nine or more digits, a hold word. Checked
    on every decoded key and string, so JSON escapes and quoting hide nothing."""
    try:
        pairs = _pairs(line)
    except RecursionError:
        return Hit("nested too deep", "", "", "")
    for key, text in pairs:
        if "@" in text and (m := EMAIL.search(text)):
            return Hit("has an email address", "an address", key, m.group(0))
        if m := NUMBER.search(NOT_A_NUMBER.sub(" ", text)):
            why = "has a phone, card, account or social security number"
            return Hit(why, "nine or more digits", key, m.group(0))
    low = _plain(" ".join(t for _, t in pairs))
    for w in words:
        if _plain(w) in low:
            return Hit("has a word from hold-words.txt", "a hold word", "", w)
    return None


def flag(line: str, words: list[str]) -> str | None:
    """check() as the one line "held" shows."""
    hit = check(line, words)
    if hit is None:
        return None
    return hit.why if hit.why == "nested too deep" else str(hit)


SCANNER_WHY = "looks like a secret (the secret check)"


def _pinned() -> str:
    """The scanner build the pre-push check trusts: its sha256, from .githooks/pre-push."""
    hook = gripe.REPO / ".githooks" / "pre-push"
    try:
        m = re.search(r"^PINNED=([0-9a-f]{64})$", hook.read_text(), re.MULTILINE)
    except OSError:
        m = None
    if not m:
        raise ScanError("the secret check cannot run (no pinned scanner in .githooks/pre-push)")
    return m.group(1)


def _scanner() -> str:
    """The pinned betterleaks, found on PATH as the pre-push check finds it."""
    pinned = _pinned()
    if not shutil.which("bwrap"):
        raise ScanError("the secret check cannot run (bubblewrap, bwrap, is not installed)")
    found = shutil.which("betterleaks")
    if not found:
        raise ScanError("the secret check cannot run (betterleaks is not installed)")
    path = os.path.realpath(found)
    try:
        with open(path, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
    except OSError as e:
        raise ScanError(f"the secret check cannot run (betterleaks cannot be read: {e.strerror})")
    if digest != pinned:
        raise ScanError("the secret check cannot run (betterleaks is not the pinned build)")
    return path


def _scan(texts: list[str]) -> dict[int, list[tuple[str, str]]]:
    """The pinned scanner over ``texts``, one per line, in the pre-push check's sandbox (no
    network, no environment, nothing of this machine but /usr), its "allow" comments
    ignored. Returns {index: [(rule id, what matched)]}. Raises ScanError if it cannot run
    or says anything but "found" or "nothing"."""
    if not texts:
        return {}
    scanner = _scanner()
    canary = _canary()
    lines = [re.sub(r"[\r\n\u2028\u2029\x0b\x0c\x85]", " ", t) for t in texts]
    inside = "/tmp"  # noqa: S108 (a tmpfs of its own, inside the sandbox)
    box = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv"]
    box += ["--setenv", "PATH", "/usr/bin", "--setenv", "HOME", inside, "--ro-bind", "/usr"]
    box += ["/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib"]
    box += ["--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev"]
    box += ["--tmpfs", inside, "--ro-bind", scanner, "/scanner", "--chdir", inside]
    cmd = [*box, "/scanner", "stdin", "--no-banner", "--no-color", "--redact=0"]
    cmd += ["--ignore-gitleaks-allow", "--report-format", "json", "--report-path", "-"]
    cmd += ["--log-level", "error", "--exit-code", "3"]
    try:
        r = subprocess.run(
            cmd,
            input=("\n".join([*lines, canary]) + "\n").encode(errors="replace"),  # lone surrogates
            capture_output=True,
            timeout=SCAN_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise ScanError(f"the secret check failed ({type(e).__name__})") from None
    if r.returncode != 3:  # 3: it found something, as it must, the made-up key at the end
        raise ScanError(f"the secret check failed (exit {r.returncode}, not the 3 it must give)")
    try:
        found = json.loads(r.stdout or b"[]")
        assert isinstance(found, list)
    except (ValueError, AssertionError):
        raise ScanError("the secret check failed (its report could not be read)") from None
    data = [ln.encode(errors="replace") for ln in [*lines, canary]]
    out: dict[int, list[tuple[str, str]]] = {}
    for f in found:
        try:
            n = int(f["StartLine"]) - 1
            last = int(f.get("EndLine", f["StartLine"])) - 1
            row = data[n]
            a, b = int(f["StartColumn"]) - 1, int(f["EndColumn"])
            rule = str(f.get("RuleID", ""))
        except (KeyError, TypeError, ValueError, IndexError):
            raise ScanError("the secret check failed (its report could not be read)") from None
        rule = rule if RULE_ID.fullmatch(rule) else "a secret"
        if last != n:  # a match across lines: every line it touches, none of them maskable
            for k in range(min(n, last), min(max(n, last), len(data) - 1) + 1):
                out.setdefault(k, []).append((rule, ""))
            continue
        value = row[max(a, 0) : max(b, a + 1)].decode("utf-8", "replace") or "?"
        out.setdefault(n, []).append((rule, value))
    ends = out.pop(len(lines), [])
    if canary not in [v for _, v in ends] and ("", "") not in [("", v) for _, v in ends]:
        raise ScanError("the secret check failed (it did not read to the end of its input)")
    return out


def _canary() -> str:
    """A made-up GitHub token, new each scan: the last line of every scan, which the scanner
    must find, or the scan proves nothing (it stopped early, skipped its input, or reports
    nothing at all)."""
    chars = string.ascii_letters + string.digits
    return "gh" + "p_" + "".join(secrets.choice(chars) for _ in range(36))


def _secrets(lines: list[str]) -> dict[int, Hit]:
    """Which of ``lines`` the scanner holds: each line is scanned whole and as its decoded
    strings (so a JSON escape hides nothing), in one run."""
    texts: list[str] = []
    owner: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        try:
            pairs = _pairs(line)
        except RecursionError:
            pairs = [("", line)]
        for key, text in pairs:
            texts.append(text)
            owner.append((i, key))
    hits: dict[int, Hit] = {}
    for n, found in sorted(_scan(texts).items()):
        i, key = owner[n]
        if i not in hits:
            rule, value = found[0]
            hits[i] = Hit(SCANNER_WHY, f"the scanner's {rule} rule", key, value)
        hits[i].values += [v for _, v in found]  # every match, so "held" masks them all
    return hits


def _plain(text: str) -> str:
    """For comparing hold words: one Unicode form, one case, single spaces."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.sub(r"[-_./]+", " ", text).split())  # "acme-corp" is "acme corp"


def _hold_words() -> list[str]:
    try:
        lines = (_dir() / "hold-words.txt").read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as e:  # never "no words" by accident
        raise CarryError(f"hold-words.txt cannot be read ({e}); nothing was sent") from None
    words = [w.strip() for w in lines if w.strip() and not w.startswith("#")]
    return [w for w in words if _plain(w)]  # a word of separators only would hold everything


def _tail(data: bytes, offset: int) -> str:
    return hashlib.sha256(data[max(0, offset - TAIL) : offset]).hexdigest()


def _new_lines(kind: str, data: bytes, st: dict, name: str) -> list[tuple[str, int]]:
    """The whole lines added since the last send, each with the offset it ends at."""
    start = st["offsets"].get(kind, 0)
    if start and (start > len(data) or st["tails"].get(kind) != _tail(data, start)):
        raise CarryError(
            f"{name} changed before the last line sent (rotated or edited); nothing was "
            f"sent. If it was rotated: lb-logs-send restart {kind} (sends it from its start)"
        )
    out, pos = [], start
    while (nl := data.find(b"\n", pos)) >= 0:  # a half-written last line waits
        out.append((data[pos:nl].decode("utf-8", "replace"), nl + 1))
        pos = nl + 1
    return out


def _hold(kind: str, end: int, line: str, why: str) -> None:
    """Hold a line, under an id made from where it is, so holding it again changes nothing."""
    hid = hashlib.sha256(f"{kind}:{end}:{line}".encode()).hexdigest()[:8]
    f = _held_dir() / f"{hid}.json"
    if not f.exists():
        doc = {"kind": kind, "line": line, "why": why, "releasable": why not in UNRELEASABLE}
        _write(f, json.dumps(doc))


def _released() -> list[tuple[Path, dict]]:
    out = []
    for f in sorted(_held_dir().glob("*.json")) if _held_dir().is_dir() else []:
        try:
            doc = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if doc.get("released"):
            out.append((f, doc))
    return out


def _finished_days(folder: Path, st: dict) -> list[Path]:
    if folder.is_symlink():
        raise CarryError(f"refused: {folder.name} is not a plain folder; telemetry stays here")
    if not folder.is_dir():
        return []  # this machine's Claude telemetry is not kept here (or goes elsewhere)
    local = datetime.now(UTC).astimezone()  # the laptop's own clock may be a day behind UTC
    today = min(datetime.now(UTC).date().isoformat(), local.date().isoformat())
    done = set(st["days"]) | set(st["too_big"])
    return [
        _named(f, folder)
        for f in sorted(folder.iterdir())
        if TELEMETRY_NAME.fullmatch(f.name) and f.name[:10] < today and f.name not in done
    ]


def _telemetry(path: Path, notes: list[str] | None = None) -> bytes:
    """A day's records without identity, each a plain-ASCII JSON object; others left out,
    and counted in ``notes``."""
    out = []
    left = 0
    for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
        if not line.strip():
            continue
        try:
            doc = json.loads(line)
        except (ValueError, RecursionError):
            left += 1
            continue
        if not isinstance(doc, dict):
            left += 1
        else:
            doc = {
                k: v for k, v in doc.items() if k not in IDENTITY and not IDENTITY_LIKE.search(k)
            }
            text = json.dumps(doc, ensure_ascii=True, separators=(",", ":"))
            if len(text) <= MAX_LINE:
                out.append(text)
            else:
                left += 1
    if left and notes is not None:
        notes.append(f"{left} telemetry record(s) of {path.name[:10]} could not go")
    return ("\n".join(out) + "\n").encode() if out else b""


def _tar(bid: str, parts: dict[str, bytes], counts: dict) -> bytes:
    buf = io.BytesIO()
    manifest = json.dumps({"version": 1, "id": bid, "parts": counts}).encode()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, body in [("manifest.json", manifest), *parts.items()]:
            info = tarfile.TarInfo(f"{bid}/{name}")
            info.size, info.mode, info.mtime = len(body), 0o600, int(time.time())
            tar.addfile(info, io.BytesIO(body))
    return buf.getvalue()


def _free_text(
    kind: str, path: Path, st: dict, new: dict, words: list[str], room: int
) -> list[str]:
    """The lines of a worklog or question log to send within ``room`` bytes; flagged ones are
    held. Sets the new offset and tail in ``new``."""
    if not path.exists():
        return []  # missing for now: the offset stays
    _named(path, path.parent)
    data = path.read_bytes()
    keep: list[str] = []
    size = 0
    new_lines = _new_lines(kind, data, st, path.name)
    secret = _secrets([raw for raw, _ in new_lines if raw.strip()])
    n = -1  # which non-blank line, as _secrets counted them
    for raw, end in new_lines:
        if raw.strip():
            n += 1
            text, why = normal(raw)
            hit = secret.get(n)
            why = why or (str(hit) if hit else None) or flag(raw, words)
            if why:
                _hold(kind, end, raw, why)
            elif text is not None:
                if size + len(text) + 1 > room:
                    new["more"] = True  # the rest goes next time
                    break
                keep.append(text)
                size += len(text) + 1
        new["offsets"][kind] = end
        new["tails"][kind] = _tail(data, end)
    return keep


def _day_parts(
    src: Path, st: dict, new: dict, size: int, parts: dict, counts: dict, notes: list
) -> int:
    """Telemetry days, then session-number days, into ``parts``; returns the new size."""
    try:
        days, size, day_notes = _telemetry_parts(src, st, new, size)
    except CarryError as e:  # telemetry is held up; the worklog and questions still go
        days, day_notes = {}, [str(e)]
    try:
        derived, size, derived_notes = _derived_parts(st, new, size)
    except ScanError:
        raise
    except (CarryError, OSError) as e:  # held up alone; the logs and telemetry still go
        derived, derived_notes = {}, [f"session numbers stay here ({e})"]
    notes += day_notes + derived_notes
    parts.update(days)
    parts.update(derived)
    if days:
        counts["telemetry"] = len(days)
    if derived:
        counts["session_numbers"] = len(derived)
        notes.append(_usage_said(derived))
    return size


def _usage_said(derived: dict[str, bytes]) -> str:
    """The usage numbers in this batch, said plainly."""
    n = {"request": 0, "tool": 0, "skill": 0}
    for body in derived.values():
        for line in body.decode().splitlines():
            kind = json.loads(line).get("kind")
            if kind in n:
                n[kind] += 1
    return (
        f"usage numbers: {n['request']} request(s), {n['tool']} tool use(s), {n['skill']} "
        f"skill(s) over {len(derived)} day(s)"
    )


def _derived_parts(st: dict, new: dict, size: int) -> tuple[dict, int, list[str]]:  # noqa: C901
    """Finished days of numbers derived from Claude's session files (session_numbers.py),
    carried into a folder of their own, never mixed with real telemetry."""
    from lumbergh import session_numbers

    folder = session_numbers.out_dir()
    parts: dict[str, bytes] = {}
    notes: list[str] = []
    if folder.is_symlink() or not folder.is_dir():
        return parts, size, notes
    local = datetime.now(UTC).astimezone()
    today = min(datetime.now(UTC).date().isoformat(), local.date().isoformat())
    words = _hold_words()
    whole = session_numbers.built_through() or ""  # only days built whole go
    for day in sorted(folder.iterdir()):
        if not TELEMETRY_NAME.fullmatch(day.name) or day.name[:10] >= today:
            continue
        if day.name[:10] > whole:
            continue
        if day.name in st["derived_days"]:
            continue
        try:  # one bad day is held up alone, and is not marked as carried
            body = _recheck_skills(_telemetry(_named(day, folder), notes), words)
        except ScanError:
            raise
        except (CarryError, OSError) as e:
            notes.append(f"session numbers for {day.name[:10]} stay here ({e})")
            continue
        if len(body) > MAX_BATCH - 64 * 1024:
            notes.append(f"session numbers for {day.name[:10]} are over the size cap and stay here")
            new["derived_days"].append(day.name)  # said once, not read again every send
            continue
        if size + len(body) > MAX_BATCH or len(parts) >= MAX_DAYS:
            break
        if body:
            parts[f"session-numbers/{day.name}"] = body
            size += len(body)
        new["derived_days"].append(day.name)
    return parts, size, notes


def _recheck_skills(body: bytes, words: list[str]) -> bytes:
    """Skill names checked again at send time, against today's hold words."""
    from lumbergh import session_numbers

    docs = [json.loads(line) for line in body.decode().splitlines()]
    named = [d for d in docs if d.get("kind") == "skill" and d.get("skill") != "held_skill"]
    secret = _secrets([str(d.get("skill")) for d in named])
    for i, doc in enumerate(named):
        doc["skill"] = "held_skill" if i in secret else session_numbers._skill(doc["skill"], words)
    out = [json.dumps(doc, ensure_ascii=True, separators=(",", ":")) for doc in docs]
    return ("\n".join(out) + "\n").encode() if out else b""


def _telemetry_parts(src: Path, st: dict, new: dict, size: int) -> tuple[dict, int, list[str]]:
    parts: dict[str, bytes] = {}
    notes: list[str] = []
    if not src.is_dir() and not src.is_symlink():
        notes.append(NO_TELEMETRY)
    for day in _finished_days(src, st):
        body = _telemetry(day, notes)
        if len(body) > MAX_BATCH - 64 * 1024:
            new["too_big"].append(day.name)
            notes.append(f"telemetry for {day.name[:10]} is over the size cap and stays here")
            continue
        if size + len(body) > MAX_BATCH or len(parts) >= MAX_DAYS:
            break  # the rest of the days go next time
        if body:
            parts[f"claude-telemetry/{day.name}"] = body
            size += len(body)
        new["days"].append(day.name)
    return parts, size, notes


def build() -> dict | None:
    """The next batch: {"id", "tar", "state" (to save once it is stored), "sent", "note"},
    or None when there is nothing new."""
    st = load_state()
    src = sources()
    words = _hold_words()
    released = _released()
    parts: dict[str, bytes] = {}
    counts: dict[str, int] = {}
    size = 0
    new = json.loads(json.dumps(st))
    new["release"] = []  # held lines in this batch: dropped from held once it is stored
    notes: list[str] = []
    room = MAX_BATCH // 4
    for kind in KINDS:
        try:
            keep = _free_text(kind, src[kind], st, new, words, room)
        except ScanError:
            raise  # no line goes unchecked
        except CarryError as e:  # this file is held up; the others still go
            notes.append(str(e))
            keep = []
        used = sum(len(k) + 1 for k in keep)
        for f, d in released:
            t = normal(d["line"])[0] if d.get("kind") == kind else None
            if t and used + len(t) + 1 <= room:
                keep.append(t)
                used += len(t) + 1
                new["release"].append(f.name)
        if keep:
            parts[f"{kind}.jsonl"] = ("\n".join(keep) + "\n").encode()
            counts[kind] = len(keep)
            size += len(parts[f"{kind}.jsonl"])
    size = _day_parts(src["telemetry"], st, new, size, parts, counts, notes)
    notes += ["more lines wait: send again"] * bool(new.pop("more", False))
    unchanged = all(new[k] == st[k] for k in ("offsets", "days", "too_big", "derived_days"))
    if not parts and unchanged and not new["release"]:
        problems = [n for n in notes if n != NO_TELEMETRY]
        if problems:
            raise CarryError("; ".join(problems))
        return None
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    bid = f"logs-{stamp}-{secrets.token_hex(4)}"
    tar = _tar(bid, parts, counts)
    return {"id": bid, "tar": tar, "state": new, "sent": counts, "note": "; ".join(notes)}


def _send_tar(data: bytes, bid: str, cfg: dict) -> tuple[str, str]:
    """("stored", id), ("refused", why) or ("unsent", why)."""
    why = "no target"
    for cmd in gripe._commands(cfg):
        try:
            r = subprocess.run(
                cmd,
                input=data,
                capture_output=True,
                timeout=SEND_TIMEOUT + len(data) / SLOWEST,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as e:
            why = str(e)
            continue
        out = r.stdout.decode(errors="replace").strip()
        if r.returncode == 0 and out == f"stored {bid}":
            kept = [
                ln
                for ln in r.stderr.decode(errors="replace").splitlines()
                if ln.startswith("kept:")
            ]
            return "stored", bid + "".join(f"; desktop {k}" for k in kept[:5])
        said = (r.stderr or r.stdout).decode(errors="replace").strip()
        refusal = next((ln for ln in said.splitlines() if ln.startswith("refused:")), None)
        if r.returncode == 1 and refusal:
            return "refused", refusal[:300]
        why = said[:300]
    return "unsent", why


def _finish(note: dict) -> None:
    for name in note["state"].pop("release", []):
        (_held_dir() / name).unlink(missing_ok=True)
    _write(_state_file(), json.dumps(note["state"]))
    _pending().unlink(missing_ok=True)
    _pending_note().unlink(missing_ok=True)


def _refresh_numbers() -> str:
    """Rebuild the session-file numbers first, so the finished days go with this send. A
    failure there is said, and holds up nothing else."""
    from lumbergh import session_numbers

    try:
        said = session_numbers.run()
    except Exception as e:  # whatever it is, the logs still go
        return f"session numbers not rebuilt ({type(e).__name__})"
    if said.startswith("session numbers: none"):
        return said
    return said.split("; ", 1)[1] if "; " in said else ""


def send(cfg: dict | None = None) -> str:
    """Send what is new. Returns one line for the person at the laptop."""
    cfg = cfg if cfg is not None else gripe.config()
    if not cfg or cfg.get("mode") != "ssh":
        raise CarryError("no gripe door here: set up laptop gripes first (LOCAL-SETUP.md)")
    with _locked():
        derived_note = _refresh_numbers()
        if _pending().exists():  # one the desktop never answered: the same batch, same id
            note = json.loads(_pending_note().read_text())
            data = _pending().read_bytes()
        else:
            try:
                batch = build()
            except CarryError as e:  # say the numbers' note too, whatever stopped the send
                said = f"{e}; {derived_note}" if derived_note else str(e)
                raise type(e)(said) from None
            if not batch:
                tele = sources()["telemetry"]
                said = "nothing new to send" + ("" if tele.is_dir() else f"; {NO_TELEMETRY}")
                said += f"; {NO_USAGE}"
                return said + (f"; {derived_note}" if derived_note else "")
            note = {k: batch[k] for k in ("id", "state", "sent", "note")}
            data = batch["tar"]
            _write(_pending_note(), json.dumps(note))
            _write(_pending(), data)
        outcome, said = _send_tar(data, note["id"], cfg)
        if outcome == "refused":
            _write(_pending_note(), json.dumps({**note, "refused": said}))
            return (
                f"the desktop refused it ({said}); it is kept. lb-logs-send discard sets it "
                "aside (in log-carry/refused/) and goes on"
            ) + (f"; {derived_note}" if derived_note else "")
        if outcome != "stored":
            return f"not sent (kept to send again): {said}" + (
                f"; {derived_note}" if derived_note else ""
            )
        _finish(note)
    kept = len(held())
    extra = [
        note.get("note") or "",
        "" if "usage numbers:" in (note.get("note") or "") else NO_USAGE,
        derived_note,
        f"{kept} line(s) held back here (see: held)" if kept else "",
    ]
    return f"sent {said}" + "".join(f"; {x}" for x in extra if x)


def discard() -> str:
    """Set aside a batch the desktop refused, and go on past its lines."""
    with _locked():
        if not _pending().exists():
            raise CarryError("no batch waiting")
        note = json.loads(_pending_note().read_text())
        if not note.get("refused"):
            raise CarryError("the waiting batch was not refused, only unanswered: send again")
        aside = _dir() / "refused"
        aside.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copy2(_pending(), aside / f"{note['id']}.tar")
        _finish(note)
    return f"set aside {note['id']} in {aside}"


def restart(kind: str) -> str:
    if kind not in KINDS:
        raise CarryError(f"restart takes one of: {', '.join(KINDS)}")
    with _locked():
        if _pending().exists():
            raise CarryError("a batch is waiting for the desktop's answer: send it first")
        st = load_state()
        st["offsets"].pop(kind, None)
        st["tails"].pop(kind, None)
        _write(_state_file(), json.dumps(st))
    return f"{kind} goes from its start next send (lines the desktop has may be filed again)"


def held() -> list[dict]:
    files = sorted(_held_dir().glob("*.json")) if _held_dir().is_dir() else []
    return [{"id": f.stem, **json.loads(f.read_text())} for f in files]


NOT_SHOWN = "(not shown: a match in it could not be masked)"


def previews(
    items: list[dict], words: list[str], width: int | None = 300
) -> list[tuple[dict, str]]:
    """Each held line as "held" shows it: in plain ASCII, every value the checks match
    masked, never in full. A line whose match cannot be found to mask is not shown, and
    no line is shown when the secret check cannot run."""
    try:
        secret = _secrets([h.get("line", "") for h in items])
    except ScanError as e:
        return [(h, f"(not shown: {e})") for h in items]
    out = []
    for i, h in enumerate(items):
        line = h.get("line", "")  # as written, as the scanner read it, so every match is found
        shown = _masked(line, words, secret.get(i))
        if shown is not NOT_SHOWN:
            shown = shown.encode("ascii", "backslashreplace").decode()  # printable anywhere
        if width is not None and len(shown) > width:
            more = len(shown) - width
            shown = f"{shown[:width]} [+{more} characters: lb-logs-send held {h.get('id', 'ID')}]"
        out.append((h, shown))
    return out


def _mask_in(line: str, value: str) -> str | None:
    """``line`` with ``value`` masked wherever it is, as written or JSON-escaped; None if
    it cannot be found."""
    forms = {value, json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]}
    found = [f for f in forms if f and f.lower() in line.lower()]
    if not value or not found:
        return None
    shown = mask(value)
    for f in found:
        line = re.sub(re.escape(f), shown.replace("\\", "\\\\"), line, flags=re.IGNORECASE)
    return line


def _masked(line: str, words: list[str], hit: Hit | None) -> str:
    """Every value the scanner matched masked, then every match of the customer-data check;
    NOT_SHOWN if any cannot be masked."""
    # the line is scanned whole and as its strings: the same value comes more than once
    if hit and "" in hit.values:
        return "(not shown: a match in it runs across lines)"
    for value in sorted(set(hit.values), key=len, reverse=True) if hit else []:
        masked = _mask_in(line, value)
        if masked is None:
            return NOT_SHOWN
        line = masked
    for _ in range(50):
        pii = check(line, words)
        if pii is None:
            return line
        if not pii.value:  # nested too deep: nothing to mask, nothing safe to show
            return "(not shown: nested too deep to check; drop it)"
        masked = _mask_in(line, pii.value)
        if masked is None:
            return NOT_SHOWN
        line = masked
    return NOT_SHOWN


def _held_file(hid: str) -> Path:
    f = _held_dir() / f"{hid}.json"
    if not re.fullmatch(r"[0-9a-f]{8}", hid) or not f.exists():
        raise CarryError(f"no held line {hid}")
    return f


def release(hid: str) -> None:
    with _locked():
        f = _held_file(hid)
        doc = json.loads(f.read_text())
        if not doc.get("releasable", True):
            raise CarryError(f"{hid} cannot go ({doc['why']}): drop it instead")
        _write(f, json.dumps({**doc, "released": True}))


def drop(hid: str) -> None:
    with _locked():
        f = _held_file(hid)
        waiting = _pending().exists() and f.name in json.loads(_pending_note().read_text())[
            "state"
        ].get("release", [])
        if waiting:
            raise CarryError(f"{hid} is in a batch waiting for the desktop's answer: send first")
        f.unlink()


def main(argv: list[str]) -> int:
    try:
        cmd = argv[0] if argv else ""
        if cmd == "send" and len(argv) == 1:
            print(send())
        elif cmd == "held" and len(argv) == 1:
            for h, shown in previews(held(), _hold_words()):
                state = " (released, goes next send)" if h.get("released") else ""
                print(f"{h['id']} {h['kind']}: {h['why']}{state}\n  {shown}")
        elif cmd == "held" and len(argv) == 2:
            f = _held_file(argv[1])
            h = {"id": argv[1], **json.loads(f.read_text())}
            ((_, shown),) = previews([h], _hold_words(), width=None)
            print(f"{h['id']} {h['kind']}: {h['why']}\n{shown}")
        elif cmd in ("release", "drop") and len(argv) == 2:
            (release if cmd == "release" else drop)(argv[1])
            print(f"{'released' if cmd == 'release' else 'dropped'} {argv[1]}")
        elif cmd == "discard" and len(argv) == 1:
            print(discard())
        elif cmd == "restart" and len(argv) == 2:
            print(restart(argv[1]))
        else:
            print(__doc__.split("\n\n")[1])
            return 2
    except CarryError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
