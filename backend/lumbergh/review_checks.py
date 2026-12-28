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
- Neither of those where the repo states its own gate (a .pre-commit-config.yaml): Lumbergh
  does not run that gate, and tells the reviewer no gate was run.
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
import tomllib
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
    # The Python tool a found check runs (pytest / ruff): its version can be compared
    # with a pull request's lock before the check is trusted (see run(pr_copy=True)).
    tool: str | None = None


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


# A repo's own stated gate, which Lumbergh does not run: pre-commit's hooks can rewrite
# files and fetch tools. Where one is stated, a guessed bare pytest/ruff is not run in its
# place either: outside the gate's environment it reports errors the gate would not.
GATE_FILES = {".pre-commit-config.yaml": "pre-commit"}


def stated_gate(workdir: str) -> str | None:
    root = Path(_repo_root(workdir))
    return next((name for f, name in GATE_FILES.items() if (root / f).is_file()), None)


def gate_text(gate: str) -> str:
    return (
        f"This repo's own gate is {gate}. Lumbergh does not run it (its hooks can rewrite "
        "files and fetch tools), and runs no guessed pytest or linter in its place. No gate "
        'was run: say "no gate run" in your Verdict line, list the gate under Not checked, '
        "and use the commit messages for any gate result they record."
    )


def detect(workdir: str) -> list[Check]:
    """The checks a review of this folder would run: found ones, then configured ones.
    A repo with a stated gate (GATE_FILES) gets only its configured ones."""
    root = _repo_root(workdir)
    return ([] if stated_gate(root) else _found(root)) + configured(root)


def _npx() -> str:
    from lumbergh import tools

    return tools.find("npx") or "npx"  # nvm's npx is not on a background PATH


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
                        tool="pytest",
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
                        tool="ruff",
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
                checks.append(
                    Check(
                        f"vitest ({rel})",
                        d,
                        [_npx(), "--no-install", "vitest", "run"],
                        tool="vitest",
                    )
                )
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


ENV_DIRS = (".venv", "node_modules")


def borrow_environment(copy: str, checkout: str) -> list[str]:
    """Give a throwaway copy of ``checkout`` (a pull request's) the checkout's own
    environments: each ``.venv`` / ``node_modules`` next to a project file is linked into
    the same place in the copy, read-only use, nothing installed. Returns what it linked."""
    linked = []
    for d in _candidates(Path(checkout)):
        rel = d.relative_to(checkout)
        for env_dir in ENV_DIRS:
            src, dst = d / env_dir, Path(copy) / rel / env_dir
            if src.is_dir() and dst.parent.is_dir() and not dst.exists():
                dst.symlink_to(src, target_is_directory=True)
                linked.append(str(rel / env_dir))
    return linked


def _pythonpath(cwd: Path, env: dict[str, str]) -> dict[str, str]:
    """The copy's own code first on the import path: a borrowed .venv usually holds an
    editable install of the checkout, which would otherwise be what the tests import."""
    first = [str(cwd)] + ([str(cwd / "src")] if (cwd / "src").is_dir() else [])
    rest = env.get("PYTHONPATH")
    return {**env, "PYTHONPATH": os.pathsep.join(first + ([rest] if rest else []))}


def _installed(cwd: Path, tool: str) -> str | None:
    """The version of ``tool`` in the .venv at ``cwd``, from its dist-info folder."""
    for info in (cwd / ".venv" / "lib").glob(f"python*/site-packages/{tool}-*.dist-info"):
        return info.name[len(tool) + 1 : -len(".dist-info")]
    return None


def _locked(cwd: Path, tool: str) -> str | None:
    """The version of ``tool`` that the uv.lock at ``cwd`` pins, if any."""
    try:
        data = tomllib.loads((cwd / "uv.lock").read_text())
    except (OSError, ValueError):
        return None
    for pkg in data.get("package", []):
        if isinstance(pkg, dict) and pkg.get("name") == tool:
            return str(pkg.get("version") or "") or None
    return None


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def _installed_all(cwd: Path) -> dict[str, tuple[str, str]]:
    """Every package in the .venv at ``cwd``: normalised name -> (name, version)."""
    found = {}
    for info in (cwd / ".venv" / "lib").glob("python*/site-packages/*.dist-info"):
        name, _, version = info.name[: -len(".dist-info")].partition("-")
        found[_norm(name)] = (name, version)
    return found


def _locked_all(cwd: Path) -> dict[str, str]:
    """Every package the uv.lock at ``cwd`` pins: normalised name -> version."""
    try:
        data = tomllib.loads((cwd / "uv.lock").read_text())
    except (OSError, ValueError):
        return {}
    return {
        _norm(str(p["name"])): str(p.get("version") or "")
        for p in data.get("package", [])
        if isinstance(p, dict) and p.get("name") and p.get("version")
    }


MISMATCH_SHOWN = 3
# Installed by the tooling itself, never listed in a project's lock.
_INSTALLER_BASICS = frozenset({"pip", "setuptools", "wheel", "_virtualenv", "uv"})


def _project_name(cwd: Path) -> str | None:
    try:
        return str(tomllib.loads((cwd / "pyproject.toml").read_text())["project"]["name"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _unlisted(c: Check) -> list[str]:
    """Packages installed in a borrowed .venv that the PR's uv.lock doesn't list: local
    imports may work only because of them (a dependency the PR forgot, still there)."""
    pinned = _locked_all(c.cwd)
    if not pinned:
        return []
    own = _norm(_project_name(c.cwd) or "")
    return [
        name
        for key, (name, _v) in sorted(_installed_all(c.cwd).items())
        if key not in pinned and key not in _INSTALLER_BASICS and key != own
    ]


def _tool_mismatch(c: Check) -> str | None:
    """For a pull request's copy: why the borrowed environment can't speak for the PR,
    or None. A linter only needs its own version to match the PR's lock; a test run
    needs every installed package to (kricanovo #35: pillow, pyarrow, websockets were the
    old versions, so its tests said nothing about the upgrade). Node: a package-lock.json
    that differs from the checkout's means the borrowed node_modules is not the PR's."""
    if c.tool == "vitest":
        modules = c.cwd / "node_modules"
        if modules.is_symlink():
            theirs = modules.resolve().parent / "package-lock.json"
            ours = c.cwd / "package-lock.json"
            try:
                if ours.read_bytes() != theirs.read_bytes():
                    return "this PR changes package-lock.json; node_modules is the checkout's"
            except OSError:
                return None
        return None
    if not c.tool:
        return None
    if c.tool != "pytest":
        have, pinned = _installed(c.cwd, c.tool), _locked(c.cwd, c.tool)
        if have and pinned and have != pinned:
            return f"{c.tool} {have} installed, this PR pins {pinned}"
        return None
    pinned_all = _locked_all(c.cwd)
    diffs = [
        f"{name} {version} installed, this PR pins {pinned_all[key]}"
        for key, (name, version) in sorted(_installed_all(c.cwd).items())
        if key in pinned_all and pinned_all[key] != version
    ]
    if not diffs:
        return None
    more = len(diffs) - MISMATCH_SHOWN
    return "; ".join(diffs[:MISMATCH_SHOWN]) + (f" (+{more} more)" if more > 0 else "")


def run(workdir: str, pr_copy: bool = False) -> tuple[str, list[dict]]:
    """Run the detected checks; returns (markdown for the reviewer, one result per check).
    ``pr_copy``: a pull request's throwaway copy with a borrowed environment (see
    borrow_environment) - its own code goes first on PYTHONPATH."""
    gate = stated_gate(workdir)
    if not gate:
        return _run_checks(detect(workdir), pr_copy)
    gate_result = [{"check": "gate", "result": f"not run: {gate}, the repo's own gate"}]
    checks = detect(workdir)
    if not checks:
        return gate_text(gate), gate_result
    text, results = _run_checks(checks, pr_copy)
    return text + "\n\n" + gate_text(gate), results + gate_result


def _run_checks(checks: list[Check], pr_copy: bool) -> tuple[str, list[dict]]:
    if not checks:
        if pr_copy:
            return (
                "Checks could not run in the pull request's copy: no environment to borrow "
                "(no .venv or node_modules in the session's checkout). Say so under Not "
                "checked.",
                [{"check": "checks", "result": "could not run: no environment"}],
            )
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
            mismatch = _tool_mismatch(c) if pr_copy else None
            if mismatch:
                results.append({"check": c.label, "result": f"not run: {mismatch}"})
                parts.append(
                    f"### {c.label}: not run\nThe borrowed environment differs from this "
                    f"pull request's lock ({mismatch}), so its result would not be the PR's. "
                    "Do not base a finding on this check; rely on CI below."
                    + (
                        " The tests could not run with this PR's dependencies: your verdict "
                        "rests on reading the diff plus CI, and the Verdict line must say so."
                        if c.tool in ("pytest", "vitest")
                        else ""
                    )
                )
                continue
            version = (
                f"{c.tool} {_installed(c.cwd, c.tool)}"
                if c.tool and _installed(c.cwd, c.tool)
                else None
            )
            t0 = time.monotonic()
            try:
                r = subprocess.run(
                    c.argv,
                    cwd=c.cwd,
                    env=(
                        _pythonpath(c.cwd, _env(home))
                        if pr_copy
                        else _env(str(Path.home()) if c.real_home else home)
                    ),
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
                {
                    "check": c.label,
                    "result": verdict,
                    "seconds": round(took, 1),
                    "failed": failed,
                    **({"version": version} if version else {}),
                }
            )
            tail = out[-OUTPUT_TAIL_CHARS:]
            unlisted = _unlisted(c) if pr_copy and c.tool == "pytest" else []
            if unlisted:
                more = len(unlisted) - MISMATCH_SHOWN
                tail = (
                    "Installed but not in this PR's lock: "
                    + ", ".join(unlisted[:MISMATCH_SHOWN])
                    + (f" (+{more} more)" if more > 0 else "")
                    + " - local imports may work only because these are still installed.\n"
                    + tail
                )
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
