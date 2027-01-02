"""local/lb-ship, run for real against a scratch machine: a prod checkout on my-local-changes,
a bare "fork", a dev checkout, a throwaway ship key, and fakes for lb-update and the Lumbergh
API. The promise under test: a failure at any step leaves no restart, no stamp and no push
after it."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

LOCAL = Path(__file__).resolve().parents[3] / "local"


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
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def m(tmp_path):
    hub = tmp_path / "fork.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "my-local-changes", str(hub))
    prod = tmp_path / "prod"
    _git(tmp_path, "init", "-q", "-b", "my-local-changes", str(prod))
    _git(prod, "config", "user.email", "t@t")
    _git(prod, "config", "user.name", "t")
    for name in ("lb-ship", "lb-ship-tag"):
        (prod / "local").mkdir(exist_ok=True)
        shutil.copy(LOCAL / name, prod / "local" / name)
    # A fake lb-update: records each run; fails when told to; says it restarted unless told
    # not to (an unrecognised setup).
    (prod / "local" / "lb-update").write_text(
        f'#!/bin/sh\necho "$*" >> "{tmp_path}/updates"\n'
        f'[ -f "{tmp_path}/break-update" ] && exit 1\n'
        f'[ -f "{tmp_path}/no-restart" ] && {{ echo "Restart Lumbergh yourself"; exit 0; }}\n'
        'echo "==> Lumbergh is back on :8420"\nexit 0\n'
    )
    for name in ("lb-ship", "lb-ship-tag", "lb-update"):
        (prod / "local" / name).chmod(0o755)
    _git(prod, "add", "-A")
    _git(prod, "commit", "-q", "-m", "base")
    _git(prod, "remote", "add", "fork", str(hub))
    # The secret check lb-ship needs installed: here a stand-in that passes.
    (prod / ".git" / "hooks" / "pre-push").write_text("#!/bin/sh\ncat >/dev/null\nexit 0\n")
    (prod / ".git" / "hooks" / "pre-push").chmod(0o755)
    _git(prod, "push", "-q", "fork", "my-local-changes")
    dev = tmp_path / "dev"  # a worktree of prod's repo, as on the desktop
    _git(prod, "worktree", "add", "-q", "-b", "dev", str(dev))
    conf = tmp_path / "conf"
    conf.mkdir()
    key = conf / "ship-signing"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    # Fake curl: the Lumbergh API. Idle unless a busy file exists; answers 401 when told to;
    # the "running" commit is prod's HEAD unless a stale file names another.
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "curl").write_text(
        "#!/bin/sh\n"
        'w=0; for a; do [ "$a" = "-w" ] && w=1; case "$a" in http*) url="$a";; esac; done\n'
        f'code=200; [ -f "{tmp_path}/unauthorized" ] && code=401\n'
        'case "$url" in\n'
        f'  */api/ship-watch/busy*) if [ -f "{tmp_path}/busy" ]; then body=\'{{"busy": "1 session(s) mid-turn"}}\'; else body=\'{{"busy": null}}\'; fi ;;\n'
        f'  */api/ship-watch/running) c=$(cat "{tmp_path}/stale" 2>/dev/null || git -C "{prod}" rev-parse HEAD); body="{{\\"commit\\": \\"$c\\"}}" ;;\n'
        "  *) body='{}' ;;\n"
        "esac\n"
        'if [ "$w" = 1 ]; then printf "%s\\n%s" "$body" "$code"; exit 0; fi\n'
        '[ "$code" = 200 ] || exit 22\n'
        'printf "%s" "$body"\n'
    )
    (fake / "curl").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{fake}:{os.environ['PATH']}",
        "LUMBERGH_SHIP_CONF": str(conf),
        "LUMBERGH_SHIP_KEY": str(key),
        "LUMBERGH_DEV_CHECKOUT": str(dev),
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "LB_SHIP_RESTART_WAIT": "4",
    }
    w = type("M", (), {})()
    w.tmp, w.hub, w.prod, w.dev, w.conf, w.env = tmp_path, hub, prod, dev, conf, env
    return w


def _feature(m, text="v2\n", rel="app.txt"):
    """A reviewed change on a branch in prod's checkout: returns its commit."""
    _git(m.prod, "checkout", "-q", "-b", "feature")
    c = _commit(m.prod, rel, text, "feat: a change")
    _git(m.prod, "checkout", "-q", "my-local-changes")
    return c


def _receipt(m, commit, verdict="SHIP", repo=None, base=None):
    tree = _git(repo or m.prod, "rev-parse", f"{commit}^{{tree}}")
    base = base or _git(m.prod, "rev-parse", "my-local-changes")
    (m.conf / "ship-reviews").mkdir(exist_ok=True)
    (m.conf / "ship-reviews" / tree).write_text(f"{verdict}\nbase={base}\nreviewed\n")


def _ship(m, *args):
    return subprocess.run(
        [str(m.prod / "local" / "lb-ship"), *args],
        env=m.env, capture_output=True, text=True, timeout=120,
    )  # fmt: skip


def _nothing_happened(m, before):
    assert _git(m.prod, "rev-parse", "HEAD") == before
    assert _git(m.prod, "tag", "-l", "ship/*") == ""
    assert _git(m.hub, "rev-parse", "my-local-changes") == before
    assert _git(m.hub, "tag", "-l") == ""
    assert not (m.tmp / "updates").exists()
    assert not _git(m.prod, "branch", "--list", "rollback/*")


def _log(m):
    return [json.loads(x) for x in (m.conf / "ship-log.jsonl").read_text().splitlines()]


def test_a_reviewed_branch_ships_all_the_way(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m)
    _receipt(m, c)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0, r.stderr + r.stdout
    assert _git(m.prod, "rev-parse", "HEAD") == c
    tag = _git(m.prod, "tag", "-l", "ship/*")
    assert tag
    assert _git(m.hub, "rev-parse", "my-local-changes") == c
    assert _git(m.hub, "rev-parse", f"{tag}^{{commit}}") == c
    assert _git(m.prod, "rev-parse", _log(m)[-1]["rollback"]) == before
    assert (m.tmp / "updates").read_text().strip() == "--no-pull"
    assert _git(m.dev, "show", "dev:app.txt") == "v2"
    assert _log(m)[-1]["state"] == "shipped"


def test_no_review_no_ship(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    _feature(m)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "no passing fresh review" in r.stderr
    _nothing_happened(m, before)
    assert _git(m.prod, "branch", "--list", "rollback/*") == ""
    assert _log(m)[-1]["state"] == "stopped"


def test_a_held_review_stops_it(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m)
    _receipt(m, c, "HOLD")
    assert _ship(m, "--branch", "feature").returncode == 1
    _nothing_happened(m, before)


def test_a_package_change_waits_for_billy(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m, rel="frontend/package.json", text="{}\n")
    _receipt(m, c)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "packages change" in r.stderr
    _nothing_happened(m, before)


def test_busy_means_no_restart(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m)
    _receipt(m, c)
    (m.tmp / "busy").touch()
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "mid-turn" in r.stderr
    _nothing_happened(m, before)


def test_a_failed_restart_puts_prod_back_and_stamps_nothing(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m)
    _receipt(m, c)
    (m.tmp / "break-update").touch()
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "prod is back on" in r.stderr
    assert _git(m.prod, "rev-parse", "HEAD") == before
    assert _git(m.prod, "tag", "-l", "ship/*") == ""
    assert _git(m.hub, "rev-parse", "my-local-changes") == before
    assert _git(m.hub, "tag", "-l") == ""


def test_not_a_fast_forward_is_refused(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m)
    _receipt(m, c)
    _commit(m.prod, "other.txt", "x\n", "a commit only on prod")
    head = _git(m.prod, "rev-parse", "HEAD")
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "not a fast-forward" in r.stderr
    assert _git(m.prod, "rev-parse", "HEAD") == head
    assert _git(m.hub, "rev-parse", "my-local-changes") == before


def test_a_failed_push_stops_after_the_stamp(m):
    c = _feature(m)
    _receipt(m, c)
    (m.hub / "hooks" / "pre-receive").write_text("#!/bin/sh\nexit 1\n")
    (m.hub / "hooks" / "pre-receive").chmod(0o755)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "the push failed" in r.stderr
    assert _git(m.hub, "tag", "-l") == ""
    assert _log(m)[-1]["state"] == "stopped"


def test_a_pr_merged_on_github_ships_by_its_tip_pushing_only_the_stamp(m):
    other = m.tmp / "github"
    _git(m.tmp, "clone", "-q", "-b", "my-local-changes", str(m.hub), str(other))
    c = _commit(other, "app.txt", "merged\n", "Merge pull request #7")
    _git(other, "push", "-q", "origin", "my-local-changes")
    _receipt(m, c, repo=other)
    r = _ship(m, "--fork-tip", "--expect", c, "--pr", "7")
    assert r.returncode == 0, r.stderr + r.stdout
    assert _git(m.prod, "rev-parse", "HEAD") == c
    tag = _git(m.prod, "tag", "-l", "ship/*")
    assert _git(m.hub, "rev-parse", f"{tag}^{{commit}}") == c
    assert "PR #7 merged on GitHub" in _git(m.prod, "cat-file", "tag", tag)
    assert _log(m)[-1]["pr"] == 7


def test_the_fork_tip_must_be_the_one_approved(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    other = m.tmp / "github"
    _git(m.tmp, "clone", "-q", "-b", "my-local-changes", str(m.hub), str(other))
    _commit(other, "app.txt", "merged\n", "a merge")
    _git(other, "push", "-q", "origin", "my-local-changes")
    r = _ship(m, "--fork-tip", "--expect", "0" * 40)
    assert r.returncode == 1
    assert "the fork's tip moved" in r.stderr
    assert _git(m.prod, "rev-parse", "HEAD") == before


def test_rollback_names_never_collide(m):
    c = _feature(m)
    _receipt(m, c)
    name = (
        f"rollback/prod-before-{c[:7]}-"
        + subprocess.run(
            ["date", "+%Y-%m-%d"], capture_output=True, text=True, check=True
        ).stdout.strip()
    )
    _git(m.prod, "branch", name)
    assert _ship(m, "--branch", "feature").returncode == 0
    assert _log(m)[-1]["rollback"] == f"{name}-2"


def test_no_ship_key_no_ship(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m)
    _receipt(m, c)
    env = {**m.env, "LUMBERGH_SHIP_KEY": str(m.tmp / "nope")}
    r = subprocess.run(
        [str(m.prod / "local" / "lb-ship"), "--branch", "feature"],
        env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert r.returncode == 1
    assert "not the machine that ships" in r.stderr
    _nothing_happened(m, before)


def test_dev_keeps_its_own_work_when_levelled(m):
    _commit(m.dev, "dev-only.txt", "mine\n", "work only on dev")
    c = _feature(m)
    _receipt(m, c)
    assert _ship(m, "--branch", "feature").returncode == 0
    assert _git(m.dev, "show", "dev:dev-only.txt") == "mine"
    assert _git(m.dev, "show", "dev:app.txt") == "v2"
    _git(m.dev, "merge-base", "--is-ancestor", c, "dev")


def test_a_dev_that_cannot_be_levelled_is_reported_not_undone(m):
    (m.dev / "app.txt").write_text("half done")
    _git(m.dev, "add", "app.txt")
    c = _feature(m)
    _receipt(m, c)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0
    assert "dev not levelled: dev has uncommitted changes" in r.stderr
    assert _git(m.hub, "rev-parse", "my-local-changes") == c


def test_a_review_of_a_diff_from_somewhere_else_does_not_count(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m)
    _receipt(m, c, base="0" * 40)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "not from prod" in r.stderr
    _nothing_happened(m, before)


def test_an_api_that_will_not_say_idle_counts_as_busy(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m)
    _receipt(m, c)
    (m.tmp / "unauthorized").touch()
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "answered 401" in r.stderr
    _nothing_happened(m, before)


def test_no_restart_means_no_stamp(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m)
    _receipt(m, c)
    (m.tmp / "no-restart").touch()
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "prod is back on" in r.stderr
    assert _git(m.prod, "rev-parse", "HEAD") == before
    assert _git(m.prod, "tag", "-l", "ship/*") == ""
    assert _git(m.hub, "tag", "-l") == ""


def test_a_restart_on_old_code_means_no_stamp(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m)
    _receipt(m, c)
    (m.tmp / "stale").write_text(before)
    env = {**m.env}
    r = subprocess.run(
        ["timeout", "200", str(m.prod / "local" / "lb-ship"), "--branch", "feature"],
        env=env, capture_output=True, text=True, timeout=240,
    )  # fmt: skip
    assert r.returncode == 1
    assert "did not bring Lumbergh up" in r.stderr
    assert _git(m.prod, "tag", "-l", "ship/*") == ""


def test_dev_keeps_its_own_edits_in_the_same_file(m):
    _commit(m.prod, "notes.txt", "a\nb\nc\nd\ne\n", "notes")
    _git(m.prod, "push", "-q", "fork", "my-local-changes")
    _git(m.dev, "merge", "-q", "--ff-only", "my-local-changes")
    _commit(m.dev, "notes.txt", "a\nb\nc\nd\nE (dev)\n", "dev edits the end")
    c = _feature(m, rel="notes.txt", text="A (shipped)\nb\nc\nd\ne\n")
    _receipt(m, c)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0, r.stderr
    assert _git(m.dev, "show", "dev:notes.txt") == "A (shipped)\nb\nc\nd\nE (dev)"


def test_a_conflict_on_dev_is_reported_and_dev_left_as_it_was(m):
    _commit(m.dev, "app.txt", "dev's own\n", "dev writes app.txt")
    dev_before = _git(m.dev, "rev-parse", "dev")
    c = _feature(m, text="shipped\n")
    _receipt(m, c)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0
    assert "conflicts in: app.txt" in r.stderr
    assert _git(m.dev, "rev-parse", "dev") == dev_before
    assert _git(m.dev, "status", "--porcelain") == ""


def test_a_rename_leaves_no_old_file_on_dev(m):
    _commit(m.prod, "old.txt", "x\n", "old file")
    _git(m.prod, "push", "-q", "fork", "my-local-changes")
    _git(m.dev, "merge", "-q", "--ff-only", "my-local-changes")
    _git(m.prod, "checkout", "-q", "-b", "feature")
    _git(m.prod, "mv", "old.txt", "new.txt")
    _git(m.prod, "commit", "-q", "-m", "rename")
    c = _git(m.prod, "rev-parse", "HEAD")
    _git(m.prod, "checkout", "-q", "my-local-changes")
    _receipt(m, c)
    assert _ship(m, "--branch", "feature").returncode == 0
    files = _git(m.dev, "ls-tree", "--name-only", "dev")
    assert "new.txt" in files
    assert "old.txt" not in files


def test_prod_is_checked_again_after_waiting_for_idle(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _feature(m)
    _receipt(m, c)
    (m.tmp / "busy").touch()
    # While the ship waits, a session edits a tracked file in prod and the work finishes.
    meddle = subprocess.Popen(
        ["sh", "-c", f'sleep 1; echo meddled > "{m.prod}/local/lb-ship-tag.note"; '
                     f'printf x >> "{m.prod}/local/lb-ship-tag"; rm "{m.tmp}/busy"'],
    )  # fmt: skip
    env = {**m.env, "LB_SHIP_BUSY_POLL": "2"}
    r = subprocess.run(
        [str(m.prod / "local" / "lb-ship"), "--branch", "feature", "--wait-busy", "3"],
        env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    meddle.wait()
    assert r.returncode == 1
    assert "uncommitted changes now" in r.stderr
    assert _git(m.prod, "rev-parse", "HEAD") == before
    assert _git(m.hub, "tag", "-l") == ""


def _merged_on_github(m):
    other = m.tmp / "github"
    _git(m.tmp, "clone", "-q", "-b", "my-local-changes", str(m.hub), str(other))
    c = _commit(other, "app.txt", "merged\n", "Merge pull request #7")
    _git(other, "push", "-q", "origin", "my-local-changes")
    _receipt(m, c, repo=other)
    return c


def _checker(m, answer, code=0):
    (m.prod / "backend").mkdir(exist_ok=True)  # where lb-ship runs the checker from
    path = m.tmp / "checker"
    path.write_text(f"#!/bin/sh\necho '{answer}'\nexit {code}\n")
    path.chmod(0o755)
    return {**m.env, "LB_SHIP_PR_CHECKER": str(path)}


def test_check_pr_runs_the_watchers_check_first(m):
    c = _merged_on_github(m)
    env = _checker(m, '{"state": "ready", "pr": 7, "title": "x"}')
    r = subprocess.run(
        [str(m.prod / "local" / "lb-ship"), "--fork-tip", "--expect", c, "--pr", "7", "--check-pr"],
        env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr + r.stdout
    assert "PR #7: merged by you" in r.stdout


@pytest.mark.parametrize(
    ("answer", "code", "words"),
    [
        ('{"state": "refused", "pr": 7, "reason": "merged by someone"}', 1, "did not pass"),
        ('{"state": "ready", "pr": 8, "title": "x"}', 0, "not PR #7"),
    ],
)
def test_check_pr_stops_a_merge_that_is_not_billys_pr(m, answer, code, words):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _merged_on_github(m)
    env = _checker(m, answer, code)
    r = subprocess.run(
        [str(m.prod / "local" / "lb-ship"), "--fork-tip", "--expect", c, "--pr", "7", "--check-pr"],
        env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert r.returncode == 1
    assert words in r.stderr
    assert _git(m.prod, "rev-parse", "HEAD") == before
    assert _git(m.hub, "tag", "-l") == ""


def test_check_pr_needs_a_real_ready_answer(m):
    before = _git(m.prod, "rev-parse", "HEAD")
    c = _merged_on_github(m)
    env = _checker(m, '{"state": "refused", "pr": 7, garbage', 0)
    r = subprocess.run(
        [str(m.prod / "local" / "lb-ship"), "--fork-tip", "--expect", c, "--pr", "7", "--check-pr"],
        env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert r.returncode == 1
    assert _git(m.prod, "rev-parse", "HEAD") == before


# -- early checks: what could fail after the restart is tried before anything moves ----------


def test_the_secret_check_runs_before_anything_moves(m):
    c = _feature(m)
    _receipt(m, c)
    before = _git(m.prod, "rev-parse", "HEAD")
    hook = m.prod / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\necho 'possible secret found' >&2\nexit 1\n")
    hook.chmod(0o755)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "nothing moved: a trial push was refused" in r.stderr
    assert "possible secret found" in r.stderr  # the hook's own report is shown
    _nothing_happened(m, before)
    assert not _git(m.prod, "branch", "--list", "rollback/*")


def test_a_fork_that_cannot_be_reached_stops_it_before_the_restart(m):
    c = _feature(m)
    _receipt(m, c)
    before = _git(m.prod, "rev-parse", "HEAD")
    _git(m.prod, "remote", "set-url", "fork", str(m.tmp / "gone.git"))
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "nothing moved: the fork (fork) cannot be reached" in r.stderr
    assert _git(m.prod, "rev-parse", "HEAD") == before
    assert not (m.tmp / "updates").exists()
    assert _git(m.prod, "tag", "-l", "ship/*") == ""
    assert not _git(m.prod, "branch", "--list", "rollback/*")


def test_a_stamp_name_taken_on_the_fork_stops_it_before_the_restart(m):
    c = _feature(m)
    _receipt(m, c)
    before = _git(m.prod, "rev-parse", "HEAD")
    day = subprocess.run(["date", "-u", "+%Y-%m-%d"], capture_output=True, text=True).stdout.strip()
    _git(m.hub, "tag", f"ship/{day}-1", before)  # on the fork only
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert f"the stamp name ship/{day}-1 is taken on the fork" in r.stderr
    assert _git(m.prod, "rev-parse", "HEAD") == before
    assert not (m.tmp / "updates").exists()
    assert _git(m.prod, "tag", "-l", "ship/*") == ""
    assert not _git(m.prod, "branch", "--list", "rollback/*")


def test_a_key_that_cannot_sign_stops_it_before_the_restart(m):
    c = _feature(m)
    _receipt(m, c)
    before = _git(m.prod, "rev-parse", "HEAD")
    key = m.conf / "ship-signing"
    key.unlink()
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "a-passphrase", "-f", str(key)], check=True
    )  # fmt: skip
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "nothing moved: the ship key cannot sign" in r.stderr
    _nothing_happened(m, before)


def test_a_fork_ahead_of_prod_stops_it_before_the_restart(m):
    c = _feature(m)
    _receipt(m, c)
    before = _git(m.prod, "rev-parse", "HEAD")
    other = m.tmp / "elsewhere"
    _git(m.tmp, "clone", "-q", "-b", "my-local-changes", str(m.hub), str(other))
    _commit(other, "other.txt", "x\n", "pushed from elsewhere")
    _git(other, "push", "-q", "origin", "my-local-changes")
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "is not behind" in r.stderr
    assert _git(m.prod, "rev-parse", "HEAD") == before
    assert not (m.tmp / "updates").exists()
    assert _git(m.prod, "tag", "-l", "ship/*") == ""
    assert not _git(m.prod, "branch", "--list", "rollback/*")


def test_a_merged_pr_gets_a_trial_push_of_its_stamp_before_the_restart(m):
    other = m.tmp / "github"
    _git(m.tmp, "clone", "-q", "-b", "my-local-changes", str(m.hub), str(other))
    c = _commit(other, "app.txt", "merged\n", "Merge pull request #7")
    _git(other, "push", "-q", "origin", "my-local-changes")
    _receipt(m, c, repo=other)
    before = _git(m.prod, "rev-parse", "HEAD")
    hook = m.prod / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\necho 'the scanner is not the reviewed build' >&2\nexit 1\n")
    r = _ship(m, "--fork-tip", "--expect", c)
    assert r.returncode == 1
    assert "nothing moved: a trial push was refused" in r.stderr
    assert _git(m.prod, "rev-parse", "HEAD") == before
    assert not (m.tmp / "updates").exists()
    assert _git(m.prod, "tag", "-l", "ship/*") == ""
    assert not _git(m.prod, "branch", "--list", "rollback/*")


def test_a_secret_check_that_is_not_installed_stops_it(m):
    c = _feature(m)
    _receipt(m, c)
    before = _git(m.prod, "rev-parse", "HEAD")
    (m.prod / ".git" / "hooks" / "pre-push").unlink()
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "nothing moved: the secret check is not installed" in r.stderr
    _nothing_happened(m, before)


def test_a_secret_check_that_is_not_the_repos_stops_it(m):
    _git(m.prod, "checkout", "-q", "-b", "feature")
    (m.prod / ".githooks").mkdir()
    (m.prod / ".githooks" / "pre-push").write_text("#!/bin/sh\nexit 0\n")
    c = _commit(m.prod, ".githooks/pre-push", "#!/bin/sh\nexit 0\n", "feat: the repo's check")
    _git(m.prod, "checkout", "-q", "my-local-changes")
    _receipt(m, c)
    before = _git(m.prod, "rev-parse", "HEAD")
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "the installed secret check is not the one this ship brings" in r.stderr
    _nothing_happened(m, before)
    # Following the line it gives installs the ship's own copy, and the ship goes through.
    fix = r.stderr.split("brings: ", 1)[1].splitlines()[0]
    subprocess.run(["sh", "-c", fix], check=True)
    assert _ship(m, "--branch", "feature").returncode == 0


def test_a_target_without_an_executable_stamp_script_stops_it(m):
    _git(m.prod, "checkout", "-q", "-b", "feature")
    (m.prod / "local" / "lb-ship-tag").chmod(0o644)
    _git(m.prod, "commit", "-q", "-am", "feat: lose the bit")
    c = _git(m.prod, "rev-parse", "HEAD")
    _git(m.prod, "checkout", "-q", "my-local-changes")
    _receipt(m, c)
    before = _git(m.prod, "rev-parse", "HEAD")
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    assert "local/lb-ship-tag is missing or not executable" in r.stderr
    _nothing_happened(m, before)


def test_git_without_a_committer_stops_it_before_the_restart(m):
    c = _feature(m)
    _receipt(m, c)
    before = _git(m.prod, "rev-parse", "HEAD")
    env = {k: v for k, v in m.env.items() if not k.startswith("GIT_COMMITTER")}
    env.update({"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "EMAIL": ""})
    _git(m.prod, "config", "--unset", "user.email")
    _git(m.prod, "config", "--unset", "user.name")
    _git(m.prod, "config", "user.useConfigOnly", "true")
    r = subprocess.run(
        [str(m.prod / "local" / "lb-ship"), "--branch", "feature"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 1
    assert "no committer name and email" in r.stderr
    _nothing_happened(m, before)


def test_something_that_breaks_during_the_wait_is_caught_after_it(m):
    c = _feature(m)
    _receipt(m, c)
    before = _git(m.prod, "rev-parse", "HEAD")
    (m.tmp / "busy").write_text("x")
    m.env["LB_SHIP_BUSY_POLL"] = "1"
    day = subprocess.run(["date", "-u", "+%Y-%m-%d"], capture_output=True, text=True).stdout.strip()
    # While it waits, the stamp name it will need is taken on the fork, and the wait ends.
    stamp = subprocess.Popen(
        ["sh", "-c", f'sleep 2; git -C "{m.hub}" tag ship/{day}-1 {before}; rm "{m.tmp}/busy"'],
    )  # fmt: skip
    r = _ship(m, "--branch", "feature", "--wait-busy", "10")
    stamp.wait()
    assert r.returncode == 1
    assert "is taken on the fork" in r.stderr
    assert _git(m.prod, "rev-parse", "HEAD") == before
    assert not (m.tmp / "updates").exists()


# -- 9. tidy-up ---------------------------------------------------------------------------------


def test_the_shipped_branchs_own_worktree_goes_and_the_branch_stays(m):
    c = _feature(m)
    _receipt(m, c)
    wt = m.tmp / "feature-wt"
    _git(m.prod, "worktree", "add", "-q", str(wt), "feature")
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0, r.stderr + r.stdout
    assert f"tidy: removed the worktree {wt}" in r.stdout
    assert not wt.exists()
    assert _git(m.prod, "rev-parse", "feature") == c
    assert m.dev.exists()  # dev is never tidied


@pytest.mark.parametrize("dirt", ["untracked", "modified"])
def test_a_worktree_with_work_in_it_is_left_and_the_ship_still_succeeds(m, dirt):
    c = _feature(m)
    _receipt(m, c)
    wt = m.tmp / "feature-wt"
    _git(m.prod, "worktree", "add", "-q", str(wt), "feature")
    (wt / ("new.txt" if dirt == "untracked" else "app.txt")).write_text("work\n")
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0, r.stderr + r.stdout
    assert f"tidy: left the worktree {wt} (it has uncommitted or untracked files)" in r.stdout
    assert (wt / ("new.txt" if dirt == "untracked" else "app.txt")).read_text() == "work\n"
    assert _log(m)[-1]["state"] == "shipped"


def test_a_worktree_something_runs_in_is_left(m):
    c = _feature(m)
    _receipt(m, c)
    wt = m.tmp / "feature-wt"
    _git(m.prod, "worktree", "add", "-q", str(wt), "feature")
    sleeper = subprocess.Popen(["sleep", "60"], cwd=wt)
    try:
        r = _ship(m, "--branch", "feature")
    finally:
        sleeper.kill()
    assert r.returncode == 0, r.stderr + r.stdout
    assert "(something is running in it)" in r.stdout
    assert wt.exists()


def test_only_the_newest_five_rollback_branches_are_kept(m):
    # Six earlier prods on prod's own line, each with its rollback branch.
    for i in range(6):
        _commit(m.prod, "history.txt", f"{i}\n", f"prod {i}")
        _git(m.prod, "branch", f"rollback/prod-before-old{i}-2026-01-0{i + 1}")
    _git(m.prod, "push", "-q", "fork", "my-local-changes")
    _git(m.prod, "branch", "rollback/dev-before-something", "HEAD~3")  # not lb-ship's: kept
    off = _commit(m.prod, "x.txt", "x\n", "never in prod")
    _git(m.prod, "reset", "-q", "--hard", "HEAD~1")
    _git(m.prod, "branch", "rollback/prod-before-off-2026-01-09", off)  # not in prod: kept
    c = _feature(m)
    _receipt(m, c)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0, r.stderr + r.stdout
    left = set(_git(m.prod, "branch", "--list", "rollback/*", "--format=%(refname:short)").split())
    assert left == {
        "rollback/prod-before-old2-2026-01-03",
        "rollback/prod-before-old3-2026-01-04",
        "rollback/prod-before-old4-2026-01-05",
        "rollback/prod-before-old5-2026-01-06",
        _log(m)[-1]["rollback"],  # the newest: this ship's own
        "rollback/dev-before-something",
        "rollback/prod-before-off-2026-01-09",
    }
    assert "tidy: removed 2 old rollback branch(es), kept the newest 5" in r.stdout
    assert "tidy: left 1 rollback branch(es) that are not all in prod" in r.stdout


def test_a_failed_tidy_up_never_fails_a_ship_that_landed(m):
    c = _feature(m)
    _receipt(m, c)
    wt = m.tmp / "feature-wt"
    _git(m.prod, "worktree", "add", "-q", str(wt), "feature")
    _git(m.prod, "worktree", "lock", str(wt))  # git will refuse to remove it
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0, r.stderr + r.stdout
    assert f"tidy: left the worktree {wt} (git would not remove it)" in r.stdout
    assert _git(m.hub, "rev-parse", "my-local-changes") == c


def test_the_fix_line_for_a_missing_hooks_folder_makes_the_folder(m):
    c = _feature(m)
    _receipt(m, c)
    shutil.rmtree(m.prod / ".git" / "hooks")
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    hooks = m.prod / ".git" / "hooks"
    assert f"install -Dm755 .githooks/pre-push '{hooks}/pre-push'" in r.stderr  # -D: makes it


def test_something_that_starts_during_the_second_checks_sends_it_back_to_waiting(m):
    c = _feature(m)
    _receipt(m, c)
    # The stand-in secret check counts its runs; on the second (the checks after the wait)
    # it makes Lumbergh busy for two seconds, as a session starting just then would.
    count, busy = m.tmp / "hook-runs", m.tmp / "busy"
    hook = m.prod / ".git" / "hooks" / "pre-push"
    hook.write_text(
        "#!/bin/sh\ncat >/dev/null\n"
        f'n=$(($(cat "{count}" 2>/dev/null || echo 0) + 1)); echo $n > "{count}"\n'
        f'if [ $n = 2 ]; then touch "{busy}"; (sleep 2; rm -f "{busy}") >/dev/null 2>&1 & fi\n'
        "exit 0\n"
    )
    hook.chmod(0o755)
    m.env["LB_SHIP_BUSY_POLL"] = "1"
    r = _ship(m, "--branch", "feature", "--wait-busy", "10")
    assert r.returncode == 0, r.stderr + r.stdout
    # before the wait, after it, again after the second wait, then the real push
    assert count.read_text().strip() == "4"
    assert _git(m.hub, "rev-parse", "my-local-changes") == c


@pytest.mark.parametrize(
    ("rel", "goes"),
    [
        (".env", False),
        ("data/results.json", False),
        ("node_modules/x/index.js", True),
        ("backend/.venv/bin/python", True),
        ("pkg/__pycache__/m.pyc", True),
    ],
)
def test_ignored_files_keep_the_worktree_unless_they_can_be_rebuilt(m, rel, goes):
    c = _feature(m)
    _receipt(m, c)
    wt = m.tmp / "feature-wt"
    _git(m.prod, "worktree", "add", "-q", str(wt), "feature")
    info = Path(_git(wt, "rev-parse", "--git-common-dir")) / "info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "exclude").write_text(".env\ndata/\nnode_modules/\n.venv/\n__pycache__/\n")
    (wt / rel).parent.mkdir(parents=True, exist_ok=True)
    (wt / rel).write_text("x\n")
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0, r.stderr + r.stdout
    assert wt.exists() is not goes
    if not goes:
        assert "it has ignored files that cannot be rebuilt" in r.stdout


def test_the_dev_checkout_named_through_a_link_is_never_tidied_whatever_it_holds(m):
    link = m.tmp / "link-to-dev"
    link.symlink_to(m.dev)
    m.env["LUMBERGH_DEV_CHECKOUT"] = str(link)
    c = _feature(m)
    _receipt(m, c)
    _git(m.dev, "checkout", "-q", "feature")  # the shipped branch, in dev's own checkout
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0, r.stderr + r.stdout
    assert f"tidy: left the worktree {m.dev} (it is a checkout lb-ship keeps)" in r.stdout
    assert m.dev.exists()


def test_dev_is_never_tidied_even_when_its_checkout_is_not_named(m):
    del m.env["LUMBERGH_DEV_CHECKOUT"]
    c = _commit(m.dev, "app.txt", "from dev\n", "feat: on dev")
    _receipt(m, c)
    r = _ship(m, "--branch", "dev")
    assert r.returncode == 0, r.stderr + r.stdout
    assert "tidy: left the dev worktree (a branch lb-ship keeps)" in r.stdout
    assert m.dev.exists()


def test_a_busy_worktree_named_through_a_link_is_still_seen_as_busy(m):
    c = _feature(m)
    _receipt(m, c)
    real = m.tmp / "real"
    real.mkdir()
    link = m.tmp / "linked"
    link.symlink_to(real)
    wt = link / "feature-wt"  # git records the linked path; /proc shows the real one
    _git(m.prod, "worktree", "add", "-q", str(wt), "feature")
    sleeper = subprocess.Popen(["sleep", "60"], cwd=wt)
    try:
        r = _ship(m, "--branch", "feature")
    finally:
        sleeper.kill()
    assert r.returncode == 0, r.stderr + r.stdout
    assert "(something is running in it)" in r.stdout
    assert wt.exists()


def test_a_worktree_git_cannot_read_is_left(m):
    c = _feature(m)
    _receipt(m, c)
    wt = m.tmp / "feature-wt"
    _git(m.prod, "worktree", "add", "-q", str(wt), "feature")
    (wt / ".git").write_text("gitdir: /nonexistent/worktree\n")  # git status fails there
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0, r.stderr + r.stdout
    assert wt.exists()
    assert "tidy: left the worktree" in r.stdout


def test_the_fix_line_for_the_repos_own_secret_check_makes_the_hooks_folder(m):
    _git(m.prod, "checkout", "-q", "-b", "feature")
    _commit(m.prod, ".githooks/pre-push", "#!/bin/sh\nexit 0\n", "the secret check")
    c = _commit(m.prod, "app.txt", "v2\n", "feat: a change")
    _git(m.prod, "checkout", "-q", "my-local-changes")
    _receipt(m, c)
    shutil.rmtree(m.prod / ".git" / "hooks")
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 1
    hooks = m.prod / ".git" / "hooks"
    assert f"mkdir -p '{hooks}' && git -C" in r.stderr


def test_a_ship_closes_its_review_record_and_logs_one_line(m):
    import sys

    m.env["LB_SHIP_RECORDER"] = f"{sys.executable} -m lumbergh.review_record"
    c = _feature(m)
    _receipt(m, c)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0, r.stderr + r.stdout
    line = _log(m)[-1]["review"]
    assert line.startswith("reviews 1 (final 1)"), line
    assert f"==> {line}" in r.stdout
    (rec,) = [
        json.loads(p.read_text()) for p in (m.conf / "reviews/changes/records").glob("*.json")
    ]
    assert (rec["closed"], rec["branch"], rec["files"]) == ("shipped", "feature", 1)
    assert rec["ship_tag"] == _log(m)[-1]["tag"]


def test_a_recorder_that_fails_never_stops_a_ship(m):
    m.env["LB_SHIP_RECORDER"] = "false"
    c = _feature(m)
    _receipt(m, c)
    r = _ship(m, "--branch", "feature")
    assert r.returncode == 0, r.stderr + r.stdout
    assert (_log(m)[-1]["state"], _log(m)[-1]["review"]) == ("shipped", None)


def test_a_ship_finishes_as_the_version_it_began_as(m):
    """Step 5 brings in the target's files: here lb-ship itself is written over in place."""
    script = m.prod / "local" / "lb-ship"
    update = m.prod / "local" / "lb-update"
    junk = "echo REPLACED; exit 7\n" * 4000
    (m.tmp / "junk").write_text(junk)
    update.write_text(
        update.read_text().replace("#!/bin/sh\n", f'#!/bin/sh\ncat "{m.tmp}/junk" > "{script}"\n')
    )
    _git(m.prod, "commit", "-qam", "an update that replaces lb-ship")
    _git(m.prod, "push", "-q", "fork", "my-local-changes")
    c = _feature(m)
    _receipt(m, c)
    r = _ship(m, "--branch", "feature")
    assert script.read_text() == junk
    assert r.returncode == 0, r.stderr + r.stdout
    assert "REPLACED" not in r.stdout
    assert _git(m.hub, "rev-parse", "my-local-changes") == c
    assert _log(m)[-1]["state"] == "shipped"
