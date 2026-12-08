"""Run a project's own tests and linters before a review, and hand the results over.

The reviewer itself stays read-only. Lumbergh runs the checks, not the reviewer, because
a project's tests can have side effects (this repo's own suite once wrote skill files
into the real ``~/.claude`` unless HOME pointed somewhere else). Running them here means
HOME can be a throwaway folder: the checks never need the Claude login, which only the
reviewer does.

Only fixed, non-writing forms run, found by looking at the folder:
- Python with a ``.venv``: ``pytest -q -p no:cacheprovider`` and ``ruff check --no-cache``
  through that venv's own executables, so nothing is synced or installed.
- A frontend whose package.json lists vitest: ``npx --no-install vitest run``.
Bytecode writing is off. Each check has a time limit and the output kept is capped.

A repo can add its own checks (anki-card-manager's offline ``ankicards validate``) in
Lumbergh's config, ``CONFIG_DIR/review/checks.json``, keyed by the repo's folder:

    {"/home/me/projects/anki": [{"label": "validate decks",
                                 "argv": [".venv/bin/ankicards", "validate"]}]}

An entry may add "real_home": true when the command needs the real HOME to find
things (only for commands confirmed read-only).

The list lives in Lumbergh's config, not in the repo, on purpose: a file inside the repo
naming commands for the server to run is something any session working there could
edit. Commands run as an argument list (never through a shell), from the repo folder,
with the same protections as the built-in checks; a relative program path must stay
inside the repo. The review dialog lists every check before it runs.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from lumbergh.constants import CONFIG_DIR

CHECK_TIMEOUT = 600  # one check
TOTAL_TIMEOUT = 1200  # all checks together
OUTPUT_TAIL_CHARS = 4000
# Look for projects in the folder itself and one level down (backend/, frontend/).
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__"}


@dataclass
class Check:
    label: str
    cwd: Path
    argv: list[str]
    # A configured check that only works with the user's real HOME (e.g. kricanovo's
    # deploy.sh status, which finds the prod clone under ~/deploy). Opt-in per entry, for
    # commands confirmed read-only; tests and linters always get a throwaway HOME.
    real_home: bool = False


def _candidates(root: Path) -> list[Path]:
    dirs = [root]
    try:
        dirs += sorted(
            p
            for p in root.iterdir()
            if p.is_dir() and p.name not in _SKIP_DIRS and not p.name.startswith(".")
        )
    except OSError:
        pass
    return dirs


def _config_file() -> Path:
    return CONFIG_DIR / "review" / "checks.json"


def configured(workdir: str) -> list[Check]:
    """The repo's own checks from Lumbergh's config (see the module docstring)."""
    try:
        data = json.loads(_config_file().read_text())
    except (OSError, ValueError):
        return []
    root = Path(workdir).resolve()
    entries = data.get(str(root)) if isinstance(data, dict) else None
    checks: list[Check] = []
    for e in entries if isinstance(entries, list) else []:
        argv = e.get("argv") if isinstance(e, dict) else None
        if not (isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv)):
            continue
        prog = Path(argv[0])
        if not prog.is_absolute() and "/" in argv[0]:
            resolved = (root / prog).resolve()
            if not resolved.is_relative_to(root) or not resolved.exists():
                continue  # a relative program must exist inside the repo
            argv = [str(resolved), *argv[1:]]
        checks.append(
            Check(
                str(e.get("label") or " ".join(argv[:2])),
                root,
                argv,
                real_home=e.get("real_home") is True,
            )
        )
    return checks


def _repo_root(workdir: str) -> str:
    """Checks belong to the whole repo, wherever in it the session's folder is (a session
    working in frontend/ still gets the backend's tests)."""
    try:
        r = subprocess.run(
            ["git", "-C", workdir, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        root = r.stdout.strip()
        return root if r.returncode == 0 and root else workdir
    except (OSError, subprocess.TimeoutExpired):
        return workdir


_FAILED_LINE = re.compile(
    r"^(?:FAILED|ERROR) \S.*|^\s*(?:FAIL|\u00d7)\s+\S.*|^\S+:\d+:\d+: [A-Z]+\d+ .*",
    re.MULTILINE,
)
FAILED_NAMES_MAX = 20


def failing_names(output: str) -> list[str]:
    """What a failed run reports: pytest's FAILED/ERROR lines, vitest's FAIL lines, and
    linter errors (ruff's concise "file:line:col: CODE message")."""
    seen: list[str] = []
    for m in _FAILED_LINE.finditer(output):
        line = m.group(0).strip()[:200]
        if line not in seen:
            seen.append(line)
    return seen[:FAILED_NAMES_MAX]


def detect(workdir: str) -> list[Check]:
    """The checks a review of this folder would run: found ones, then configured ones."""
    root = _repo_root(workdir)
    return _found(root) + configured(root)


def _found(workdir: str) -> list[Check]:
    checks: list[Check] = []
    for d in _candidates(Path(workdir)):
        venv_bin = d / ".venv" / "bin"
        if (d / "pyproject.toml").is_file() and (venv_bin / "python").exists():
            rel = d.name if d != Path(workdir) else "."
            if (venv_bin / "pytest").exists():
                checks.append(
                    Check(
                        f"pytest ({rel})",
                        d,
                        [str(venv_bin / "python"), "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                    )
                )
            if (venv_bin / "ruff").exists():
                checks.append(
                    Check(
                        f"ruff check ({rel})",
                        d,
                        [
                            str(venv_bin / "ruff"),
                            "check",
                            "--no-cache",
                            "--output-format=concise",
                            ".",
                        ],
                    )
                )
        pkg = d / "package.json"
        if pkg.is_file() and (d / "node_modules" / ".bin" / "vitest").exists():
            try:
                data = json.loads(pkg.read_text())
            except (OSError, ValueError):
                data = {}
            deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
            if "vitest" in deps:
                rel = d.name if d != Path(workdir) else "."
                checks.append(Check(f"vitest ({rel})", d, ["npx", "--no-install", "vitest", "run"]))
    return checks


def _env(home: str) -> dict[str, str]:
    # Nothing of Lumbergh's own environment may reach a project's tests: the dev
    # sandbox runs with LUMBERGH_DEV_SANDBOX / LUMBERGH_DATA_DIR set, and Lumbergh's own
    # suite then failed a test that checks it is *not* the sandbox (review R3).
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("TMUX", "TMUX_PANE") and not k.startswith("LUMBERGH_")
    }
    env.update(
        {
            "HOME": home,
            "PYTHONDONTWRITEBYTECODE": "1",
            "RUFF_NO_CACHE": "true",
            "UV_NO_SYNC": "1",
            "UV_OFFLINE": "1",
            "npm_config_offline": "true",
            "CI": "1",
        }
    )
    return env


def run(workdir: str) -> tuple[str, list[dict]]:
    """Run the detected checks; returns (markdown for the reviewer, one result per check)."""
    checks = detect(workdir)
    if not checks:
        return (
            "No tests or linters found to run (looked for a .venv with pytest/ruff and vitest).",
            [],
        )
    results: list[dict] = []
    parts: list[str] = []
    deadline = time.monotonic() + TOTAL_TIMEOUT
    with tempfile.TemporaryDirectory(prefix="lumbergh-review-home-") as home:
        for c in checks:
            left = deadline - time.monotonic()
            if left <= 0:
                results.append({"check": c.label, "result": "skipped (time budget used up)"})
                parts.append(f"### {c.label}\nskipped: the checks' time budget was used up")
                continue
            t0 = time.monotonic()
            try:
                r = subprocess.run(
                    c.argv,
                    cwd=c.cwd,
                    env=_env(str(Path.home()) if c.real_home else home),
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=min(CHECK_TIMEOUT, left),
                    stdin=subprocess.DEVNULL,
                )
                code: int | str = r.returncode
                out = (r.stdout + r.stderr).strip()
            except subprocess.TimeoutExpired:
                code, out = "timeout", f"stopped after {int(min(CHECK_TIMEOUT, left))}s"
            except OSError as e:
                code, out = "could not run", str(e)
            took = time.monotonic() - t0
            verdict = "passed" if code == 0 else f"FAILED (exit {code})"
            failed = failing_names(out) if code != 0 else []
            results.append(
                {"check": c.label, "result": verdict, "seconds": round(took, 1), "failed": failed}
            )
            tail = out[-OUTPUT_TAIL_CHARS:]
            names = ("Failing: " + "; ".join(failed) + "\n") if failed else ""
            parts.append(
                f"### {c.label}: {verdict} in {took:.0f}s\n{names}`{' '.join(Path(a).name if i == 0 else a for i, a in enumerate(c.argv))}`"
                f" in `{c.cwd}`\n```\n{tail}\n```"
            )
    failing = [f"{r['check']}: {n}" for r in results for n in r.get("failed", [])]
    head = ("**Failing checks:** " + "; ".join(failing) + "\n\n") if failing else ""
    return head + "\n\n".join(parts), results


# Files bigger than this are compared by size and modification time instead of content.
HASH_MAX_BYTES = 5_000_000


def snapshot(workdir: str) -> dict[str, str] | None:
    """Every changed or untracked file in the work tree with its git status and a hash of
    its content, so a later snapshot shows any file that was touched, including one that
    was already modified before (review R2a: comparing status lines alone missed those).
    None when git can't say."""
    try:
        r = subprocess.run(
            ["git", "-C", workdir, "status", "--porcelain", "-z", "--untracked-files=all"],
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    entries = r.stdout.decode(errors="replace").split("\0")
    out: dict[str, str] = {}
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        if "R" in status or "C" in status:
            i += 1  # a rename/copy is followed by its original path
        try:
            f = Path(workdir) / path
            st = f.stat()
            if st.st_size > HASH_MAX_BYTES:
                # Too big to read twice per review: size and mtime stand in for content.
                digest = f"size={st.st_size} mtime={st.st_mtime_ns}"
            else:
                digest = hashlib.sha1(f.read_bytes(), usedforsecurity=False).hexdigest()
        except OSError:
            digest = "gone"
        out[path] = f"{status} {digest}"
    return out


def touched(before: dict[str, str] | None, after: dict[str, str] | None) -> list[str]:
    """Files whose status or content differs between two snapshots."""
    if before is None or after is None:
        return []
    return sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))
