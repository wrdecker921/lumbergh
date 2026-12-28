"""The project's own checks run before a review: found, isolated, reported."""

import os
from pathlib import Path

from lumbergh import review_checks


def _stub(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)


def _python_project(
    root: Path, pytest_body: str = 'echo "HOME=$HOME PYC=$PYTHONDONTWRITEBYTECODE"'
) -> None:
    (root / "pyproject.toml").write_text("[project]\nname='x'\n")
    # The venv's python is a stub that ignores "-m pytest ..." and runs the body.
    _stub(root / ".venv" / "bin" / "python", pytest_body)
    _stub(root / ".venv" / "bin" / "pytest", "exit 0")
    _stub(root / ".venv" / "bin" / "ruff", 'echo "ruff $*"; exit 1')


def test_finds_python_checks_here_and_a_frontend_one_level_down(tmp_path):
    _python_project(tmp_path)
    fe = tmp_path / "frontend"
    fe.mkdir()
    (fe / "package.json").write_text('{"devDependencies": {"vitest": "^3"}}')
    _stub(fe / "node_modules" / ".bin" / "vitest", "exit 0")
    labels = [c.label for c in review_checks.detect(str(tmp_path))]
    assert labels == ["pytest (.)", "ruff check (.)", "vitest (frontend)"]
    argv = {c.label: c.argv for c in review_checks.detect(str(tmp_path))}
    assert argv["pytest (.)"][1:] == ["-m", "pytest", "-q", "-p", "no:cacheprovider"]
    assert argv["ruff check (.)"][1:] == ["check", "--no-cache", "--output-format=concise", "."]
    # npx by its resolved path where one is found (nvm's is not on a background PATH)
    assert argv["vitest (frontend)"][0].endswith("npx")
    assert argv["vitest (frontend)"][1:] == ["--no-install", "vitest", "run"]


def test_no_venv_means_no_python_checks(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    assert review_checks.detect(str(tmp_path)) == []
    text, results = review_checks.run(str(tmp_path))
    assert "No tests or linters found" in text
    assert results == []


def test_checks_run_with_a_throwaway_home_and_report_failures(tmp_path):
    _python_project(tmp_path)
    text, results = review_checks.run(str(tmp_path))
    assert [r["result"] for r in results] == ["passed", "FAILED (exit 1)"]
    home = text.split("HOME=", 1)[1].split()[0]
    assert home != os.environ.get("HOME")
    assert "lumbergh-review-home-" in home
    assert not Path(home).exists()  # cleaned up afterwards
    assert "PYC=1" in text
    assert "ruff check --no-cache --output-format=concise ." in text


def test_a_hung_check_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(review_checks, "CHECK_TIMEOUT", 1)
    _python_project(tmp_path, pytest_body="sleep 5")
    _, results = review_checks.run(str(tmp_path))
    assert results[0]["result"] == "FAILED (exit timeout)"


def _config(tmp_path, monkeypatch, data):
    cfg = tmp_path / "cfg"
    (cfg / "review").mkdir(parents=True)
    (cfg / "review" / "checks.json").write_text(__import__("json").dumps(data))
    monkeypatch.setattr(review_checks, "CONFIG_DIR", cfg)


def test_a_repo_can_add_its_own_checks_from_lumberghs_config(tmp_path, monkeypatch):
    repo = tmp_path / "anki"
    _stub(repo / ".venv" / "bin" / "ankicards", 'echo "validated $*"')
    _config(
        tmp_path,
        monkeypatch,
        {str(repo): [{"label": "validate decks", "argv": [".venv/bin/ankicards", "validate"]}]},
    )
    checks = review_checks.detect(str(repo))
    assert [c.label for c in checks] == ["validate decks"]
    assert checks[0].argv == [str(repo / ".venv" / "bin" / "ankicards"), "validate"]
    text, results = review_checks.run(str(repo))
    assert results[0]["result"] == "passed"
    assert "validated validate" in text


def test_other_repos_and_escaping_programs_get_nothing(tmp_path, monkeypatch):
    repo = tmp_path / "anki"
    repo.mkdir()
    _stub(tmp_path / "outside.sh", "echo hi")
    _config(
        tmp_path,
        monkeypatch,
        {
            str(repo): [
                {"label": "escape", "argv": ["../outside.sh"]},
                {"label": "missing", "argv": [".venv/bin/nope"]},
                {"label": "bad", "argv": "rm -rf /"},
            ],
            str(tmp_path / "other"): [{"label": "x", "argv": ["true"]}],
        },
    )
    assert review_checks.detect(str(repo)) == []


def test_configured_commands_never_go_through_a_shell(tmp_path, monkeypatch):
    repo = tmp_path / "r"
    repo.mkdir()
    _config(
        tmp_path,
        monkeypatch,
        {str(repo): [{"label": "echo", "argv": ["echo", "a;", "touch", "x"]}]},
    )
    text, _ = review_checks.run(str(repo))
    assert "a; touch x" in text  # printed as words, not run as a second command
    assert not (repo / "x").exists()


def test_lumberghs_own_environment_never_reaches_the_checks(tmp_path, monkeypatch):
    # R3: the dev sandbox's LUMBERGH_DEV_SANDBOX / LUMBERGH_DATA_DIR leaked into
    # Lumbergh's own test run and failed a test.
    monkeypatch.setenv("LUMBERGH_DEV_SANDBOX", "1")
    monkeypatch.setenv("LUMBERGH_DATA_DIR", "/somewhere")
    _python_project(
        tmp_path, pytest_body='echo "SB=[$LUMBERGH_DEV_SANDBOX] DD=[$LUMBERGH_DATA_DIR]"'
    )
    text, _ = review_checks.run(str(tmp_path))
    assert "SB=[] DD=[]" in text


def test_failing_test_names_lead_the_results(tmp_path):
    _python_project(
        tmp_path,
        pytest_body=(
            'echo "FAILED tests/test_a.py::test_one - assert 1 == 2"; '
            'echo "ERROR tests/test_b.py::test_two"; echo "1 failed"; exit 1'
        ),
    )
    text, results = review_checks.run(str(tmp_path))
    assert text.startswith(
        "**Failing checks:** pytest (.): FAILED tests/test_a.py::test_one - assert 1 == 2; "
        "pytest (.): ERROR tests/test_b.py::test_two"
    )
    assert results[0]["failed"] == [
        "FAILED tests/test_a.py::test_one - assert 1 == 2",
        "ERROR tests/test_b.py::test_two",
    ]


def test_checks_come_from_the_repo_root_not_the_session_folder(tmp_path):
    import subprocess as sp

    _python_project(tmp_path)
    (tmp_path / "frontend").mkdir()
    sp.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    labels = [c.label for c in review_checks.detect(str(tmp_path / "frontend"))]
    assert labels[:2] == ["pytest (.)", "ruff check (.)"]


def test_big_files_are_compared_without_reading_them(tmp_path, monkeypatch):
    # Re-review C-R4: hashing a large untracked file on every review was slow.
    import subprocess as sp

    sp.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * 100)
    monkeypatch.setattr(review_checks, "HASH_MAX_BYTES", 10)
    reads = []
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: reads.append(self.name) or real(self))
    before = review_checks.snapshot(str(tmp_path))
    assert "big.bin" not in reads
    big.write_bytes(b"y" * 120)
    assert review_checks.touched(before, review_checks.snapshot(str(tmp_path))) == ["big.bin"]


def test_lint_errors_lead_the_results_too(tmp_path):
    # chapparal's review saw "ruff check FAILED" but not which rule or line.
    _python_project(tmp_path)
    _stub(
        tmp_path / ".venv" / "bin" / "ruff",
        'echo "chapparal/family.py:640:1: E402 Module level import not at top of file"; exit 1',
    )
    text, results = review_checks.run(str(tmp_path))
    assert results[1]["failed"] == [
        "chapparal/family.py:640:1: E402 Module level import not at top of file"
    ]
    assert "**Failing checks:**" in text
    assert "ruff check (.): chapparal/family.py:640:1: E402" in text


def test_a_configured_check_can_opt_into_the_real_home(tmp_path, monkeypatch):
    repo = tmp_path / "k"
    _stub(repo / "scripts" / "status.sh", 'echo "HOME=$HOME"')
    _config(
        tmp_path,
        monkeypatch,
        {
            str(repo): [
                {"label": "status", "argv": ["scripts/status.sh"], "real_home": True},
                {"label": "plain", "argv": ["scripts/status.sh"]},
            ]
        },
    )
    text, _ = review_checks.run(str(repo))
    real, temp = [line for line in text.splitlines() if line.startswith("HOME=")]
    assert real == f"HOME={Path.home()}"
    assert "lumbergh-review-home-" in temp


def test_vitest_in_a_pr_copy_is_not_run_when_the_pr_changes_package_lock(tmp_path):
    from lumbergh import review_checks

    checkout, copy = tmp_path / "checkout", tmp_path / "copy"
    for d, lock in ((checkout, '{"v": 1}'), (copy, '{"v": 2}')):
        d.mkdir()
        (d / "package.json").write_text('{"devDependencies": {"vitest": "1"}}')
        (d / "package-lock.json").write_text(lock)
    (checkout / "node_modules" / ".bin").mkdir(parents=True)
    (checkout / "node_modules" / ".bin" / "vitest").write_text("")
    review_checks.borrow_environment(str(copy), str(checkout))
    _text, results = review_checks.run(str(copy), pr_copy=True)
    assert results == [
        {
            "check": "vitest (.)",
            "result": "not run: this PR changes package-lock.json; node_modules is the checkout's",
        }
    ]


def test_a_pr_copys_test_run_names_installed_packages_its_lock_no_longer_lists(tmp_path):
    # An import can pass locally only because a package the lock dropped is still
    # installed (kricanovo still had packages #32 removed; the httpx2 case). Named, not
    # skipped.
    from lumbergh import review_checks

    checkout, copy = tmp_path / "checkout", tmp_path / "copy"
    for d in (checkout, copy):
        d.mkdir()
        (d / "pyproject.toml").write_text('[project]\nname = "proj"\n')
    (copy / "uv.lock").write_text(
        '[[package]]\nname = "pytest"\nversion = "9.0.0"\n\n'
        '[[package]]\nname = "proj"\nversion = "0.1.0"\n'
    )
    vbin = checkout / ".venv" / "bin"
    vbin.mkdir(parents=True)
    (vbin / "python").write_text("#!/bin/sh\nexit 0\n")
    (vbin / "python").chmod(0o755)
    (vbin / "pytest").write_text("")
    site = checkout / ".venv" / "lib" / "python3.12" / "site-packages"
    site.mkdir(parents=True)
    for d in ("pytest-9.0.0", "proj-0.1.0", "pip-25.0", "httpx2-1.0.0", "old_thing-2.0"):
        (site / f"{d}.dist-info").mkdir()
    review_checks.borrow_environment(str(copy), str(checkout))
    text, results = review_checks.run(str(copy), pr_copy=True)
    assert results[0]["result"] == "passed"  # not skipped for this alone
    assert "Installed but not in this PR's lock: httpx2, old_thing" in text
    assert "pip" not in text.split("Installed but not in this PR's lock:")[1].split("\n")[0]


def test_a_repo_whose_gate_is_pre_commit_gets_no_guessed_pytest(tmp_path):
    # A bare pytest outside the repo's gate reported collection errors in files the change
    # never touched; the gate (pre-commit) supplies the test dependencies.
    _python_project(tmp_path)
    (tmp_path / ".pre-commit-config.yaml").write_text("repos: []\n")
    assert review_checks.stated_gate(str(tmp_path)) == "pre-commit"
    assert review_checks.detect(str(tmp_path)) == []
    text, results = review_checks.run(str(tmp_path))
    assert "pre-commit" in text
    assert 'say "no gate run" in your Verdict line' in text
    assert results == [{"check": "gate", "result": "not run: pre-commit, the repo's own gate"}]


def test_configured_checks_still_run_next_to_a_stated_gate(tmp_path, monkeypatch):
    repo = tmp_path / "work"
    repo.mkdir()
    _python_project(repo)
    (repo / ".pre-commit-config.yaml").write_text("repos: []\n")
    _stub(repo / "bin" / "parse", 'echo "parsed"')
    _config(tmp_path, monkeypatch, {str(repo): [{"label": "parse", "argv": ["bin/parse"]}]})
    assert [c.label for c in review_checks.detect(str(repo))] == ["parse"]
    text, results = review_checks.run(str(repo))
    assert (results[0]["check"], results[0]["result"]) == ("parse", "passed")
    assert results[-1]["check"] == "gate"
    assert "parsed" in text
    assert "pre-commit" in text
