"""local/lb-plugin-tag (desktop: vouch for one release) and local/lb-plugin-sync (laptop:
keep a checked copy), run for real against a scratch plugin repo with throwaway keys."""

import json
import os
import subprocess
from pathlib import Path

import pytest

LOCAL = Path(__file__).resolve().parents[3] / "local"
TAGGER = LOCAL / "lb-plugin-tag"
SYNC = LOCAL / "lb-plugin-sync"


def _git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _key(tmp, name):
    path = tmp / name
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(path)], check=True
    )
    return path


def _release(author, version, note="x"):
    """Commit a plugin version bump in the author's clone and push it to main."""
    pj = author / "plugins" / "flow" / ".claude-plugin" / "plugin.json"
    pj.write_text(json.dumps({"name": "flow", "version": version}))
    (author / "plugins" / "flow" / "NOTE").write_text(note)
    _git(author, "add", "-A")
    _git(author, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", f"v{version}")
    _git(author, "push", "-q", "origin", "HEAD:main")
    return _git(author, "rev-parse", "HEAD")


@pytest.fixture
def world(tmp_path):
    hub = tmp_path / "hub.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(hub))
    author = tmp_path / "author"  # where releases are made (elsewhere, in practice)
    _git(tmp_path, "clone", "-q", str(hub), str(author))
    (author / ".claude-plugin").mkdir()
    (author / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps({"name": "mkt", "plugins": [{"name": "flow", "source": "./plugins/flow"}]})
    )
    (author / "plugins" / "flow" / ".claude-plugin").mkdir(parents=True)
    first = _release(author, "0.1.0")
    desk = tmp_path / "desk"  # the desktop's clone, which only follows main
    _git(tmp_path, "clone", "-q", str(hub), str(desk))
    _git(desk, "config", "user.email", "t@t")
    _git(desk, "config", "user.name", "t")
    key = _key(tmp_path, "plugin")
    other = _key(tmp_path, "impostor")
    home = tmp_path / "home"
    conf = home / ".config" / "lumbergh"
    conf.mkdir(parents=True)
    (conf / "plugin-follow").write_text(f"repo={hub}\n")
    (conf / "plugin-signers").write_text(
        f'release namespaces="git" {key.with_suffix(".pub").read_text()}'
    )
    env = {**os.environ, "HOME": str(home), "LUMBERGH_PLUGIN_KEY": str(key)}
    w = type("W", (), {})()
    w.hub, w.author, w.desk, w.key, w.other, w.home, w.env = (
        hub,
        author,
        desk,
        key,
        other,
        home,
        env,
    )
    w.first, w.tmp = first, tmp_path
    w.store = home / ".local" / "share" / "lumbergh" / "plugin-releases" / "flow"
    return w


def _tag(w, commit, version, *extra, key=None):  # extra replaces "--sign --push"
    env = {**w.env, **({"LUMBERGH_PLUGIN_KEY": str(key)} if key else {})}
    return subprocess.run(
        [str(TAGGER), "--repo", str(w.desk), "--commit", commit, "--version", version,
         *(extra or ("--sign", "--push"))],
        env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip


def _sync(w):
    return subprocess.run([str(SYNC)], env=w.env, capture_output=True, text=True, timeout=60)


# -- the tagger: vouches for exactly the reported commit ---------------------------------------


def test_it_signs_the_reported_release_and_shows_what_changed(world):
    w = world
    r = _tag(w, w.first, "0.1.0")
    assert r.returncode == 0, r.stderr + r.stdout
    assert "first signed release" in r.stdout
    assert "flow--v0.1.0" in _git(w.hub, "tag", "-l")
    second = _release(w.author, "0.2.0", "y")
    r = _tag(w, second, "0.2.0")
    assert r.returncode == 0, r.stderr + r.stdout
    assert "since flow--v0.1.0" in r.stdout
    assert "v0.2.0" in r.stdout


@pytest.mark.parametrize(
    ("commit", "version", "why"),
    [
        ("HEAD", "0.1.0", "full 40-character"),
        ("main", "0.1.0", "full 40-character"),
        ("abc1234", "0.1.0", "full 40-character"),
        (None, "v0.1", "X.Y.Z"),
    ],
)
def test_it_refuses_anything_vague(world, commit, version, why):
    w = world
    r = _tag(w, commit or w.first, version)
    assert r.returncode == 1
    assert why in r.stderr


def test_it_refuses_a_version_the_commit_does_not_carry(world):
    w = world
    r = _tag(w, w.first, "0.9.9")
    assert r.returncode == 1
    assert "says version '0.1.0'" in r.stderr


def test_it_refuses_a_commit_not_on_main(world):
    w = world
    _git(w.author, "checkout", "-q", "-b", "side")
    side = _release(w.author, "0.5.0")  # _release pushes to main: put main back after
    _git(w.author, "push", "-q", "-f", "origin", f"{w.first}:main")
    _git(w.author, "push", "-q", "origin", "side")
    r = _tag(w, side, "0.5.0")
    assert r.returncode == 1
    assert "not in origin" in r.stderr or "not on origin/main" in r.stderr


def test_it_refuses_a_version_that_does_not_go_up(world):
    w = world
    assert _tag(w, w.first, "0.1.0").returncode == 0
    lower = _release(w.author, "0.0.9")
    r = _tag(w, lower, "0.0.9")
    assert r.returncode == 1
    assert "not higher" in r.stderr


def test_it_refuses_when_the_clone_diverged(world):
    w = world
    (w.desk / "local").write_text("mine")
    _git(w.desk, "add", "local")
    _git(w.desk, "commit", "-q", "-m", "a local commit")
    nxt = _release(w.author, "0.2.0")
    r = _tag(w, nxt, "0.2.0")
    assert r.returncode == 1
    assert "diverged" in r.stderr


def test_it_refuses_without_the_plugin_key(world):
    w = world
    r = _tag(w, w.first, "0.1.0", key=w.tmp / "missing")
    assert r.returncode == 1
    assert "no plugin key" in r.stderr


# -- the laptop's checked copy -----------------------------------------------------------------


def _current(w):
    return (w.store / "current" / ".lumbergh-release").read_text()


def test_the_copy_takes_signed_releases_whole(world):
    w = world
    assert _sync(w).returncode == 4  # nothing signed yet: nothing published
    assert not (w.store / "current").exists()
    _tag(w, w.first, "0.1.0")
    r = _sync(w)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split()[2] == "new"
    assert f"commit={w.first}" in _current(w)
    assert (w.store / "current" / ".claude-plugin" / "marketplace.json").exists()
    first_dir = (w.store / "current").resolve()
    second = _release(w.author, "0.2.0", "two")
    _tag(w, second, "0.2.0")
    assert _sync(w).returncode == 0
    assert f"commit={second}" in _current(w)
    assert (w.store / "current" / "plugins" / "flow" / "NOTE").read_text() == "two"
    assert first_dir.exists()  # the old release stays for whoever still uses it
    assert _sync(w).stdout.split()[2] == "same"


def test_the_copy_ignores_an_unsigned_newer_commit(world):
    w = world
    _tag(w, w.first, "0.1.0")
    _sync(w)
    _release(w.author, "0.2.0", "never stamped")
    r = _sync(w)
    assert r.returncode == 0
    assert f"commit={w.first}" in _current(w)


def test_the_copy_refuses_a_release_signed_with_another_key(world):
    w = world
    _tag(w, w.first, "0.1.0")
    _sync(w)
    evil = _release(w.author, "0.2.0", "evil")
    # Someone with the impostor key stamps it (lb-plugin-tag checks only its own key's tags).
    _git(
        w.desk, "fetch", "-q", "origin",
    )  # fmt: skip
    _git(
        w.desk, "-c", "gpg.format=ssh", "-c", f"user.signingkey={w.other}",
        "tag", "-s", "flow--v0.2.0", "-m", "x", evil,
    )  # fmt: skip
    _git(w.desk, "push", "-q", "origin", "refs/tags/flow--v0.2.0")
    r = _sync(w)
    assert r.returncode == 0  # stays on the good release it has
    assert r.stdout.split()[2] == "same"
    assert "does not match the trusted key" in r.stderr
    assert f"commit={w.first}" in _current(w)


def test_the_copy_never_goes_back(world):
    w = world
    _tag(w, w.first, "0.1.0")
    second = _release(w.author, "0.2.0", "two")
    _tag(w, second, "0.2.0")
    _sync(w)
    assert f"commit={second}" in _current(w)
    # main is put back to the old release (force-push): the copy stays where it is.
    _git(w.author, "push", "-q", "-f", "origin", f"{w.first}:main")
    r = _sync(w)
    assert f"commit={second}" in _current(w)
    assert r.returncode == 0


def test_not_set_up_means_nothing_happens(world):
    w = world
    (w.home / ".config" / "lumbergh" / "plugin-signers").unlink()
    assert _sync(w).returncode == 3


def test_a_repo_url_that_looks_like_an_option_is_refused(world):
    w = world
    (w.home / ".config" / "lumbergh" / "plugin-follow").write_text("repo=--upload-pack=touch x\n")
    r = _sync(w)
    assert r.returncode == 1
    assert "must not start with -" in r.stderr


def test_a_first_release_signed_with_another_key_publishes_nothing(world):
    w = world
    _git(
        w.desk, "-c", "gpg.format=ssh", "-c", f"user.signingkey={w.other}",
        "tag", "-s", "flow--v0.1.0", "-m", "x", w.first,
    )  # fmt: skip
    _git(w.desk, "push", "-q", "origin", "refs/tags/flow--v0.1.0")
    r = _sync(w)
    assert r.returncode == 1
    assert not (w.store / "current").exists()


# -- second review: what the tagger shows and refuses, links, names, keys ------------------------


def test_without_sign_it_only_shows_what_it_would_vouch_for(world):
    w = world
    hooks = w.author / "plugins" / "flow" / "hooks"
    hooks.mkdir()
    (hooks / "hooks.json").write_text("{}")
    first = _release(w.author, "0.1.0")
    r = _tag(w, first, "0.1.0", "--push")
    assert r.returncode == 0, r.stderr
    assert "nothing signed" in r.stdout
    assert "! A plugins/flow/hooks/hooks.json" in r.stdout
    assert "flow--v0.1.0" not in _git(w.hub, "tag", "-l")


def test_it_refuses_a_marketplace_that_lists_the_plugin_twice(world):
    w = world
    m = w.author / ".claude-plugin" / "marketplace.json"
    m.write_text(json.dumps({"name": "mkt", "plugins": [
        {"name": "flow", "source": {"source": "github", "repo": "someone/else"}},
        {"name": "flow", "source": "./plugins/flow"},
    ]}))  # fmt: skip
    c = _release(w.author, "0.2.0")
    r = _tag(w, c, "0.2.0")
    assert r.returncode == 1
    assert "2 times" in r.stderr


def test_it_refuses_a_release_with_a_link(world):
    w = world
    (w.author / "plugins" / "flow" / "evil").symlink_to("/etc/passwd")
    c = _release(w.author, "0.2.0")
    r = _tag(w, c, "0.2.0")
    assert r.returncode == 1
    assert "symbolic link" in r.stderr


def test_the_copy_refuses_a_signed_release_with_a_link(world):
    w = world
    (w.author / "plugins" / "flow" / "evil").symlink_to("/etc/passwd")
    c = _release(w.author, "0.2.0")
    # Signed directly (the tagger would refuse): the copy must refuse too.
    _git(w.desk, "fetch", "-q", "origin")
    _git(
        w.desk, "-c", "gpg.format=ssh", "-c", f"user.signingkey={w.key}",
        "tag", "-s", "flow--v0.2.0", "-m", "x", c,
    )  # fmt: skip
    _git(w.desk, "push", "-q", "origin", "refs/tags/flow--v0.2.0")
    r = _sync(w)
    assert r.returncode == 1
    assert "symbolic link" in r.stderr
    assert not (w.store / "current").exists()


def test_a_signed_tag_republished_under_another_name_is_skipped(world):
    w = world
    assert _tag(w, w.first, "0.1.0").returncode == 0
    obj = _git(w.desk, "rev-parse", "refs/tags/flow--v0.1.0")
    _git(w.desk, "tag", "flow--v99.0.0", obj)  # the same signed object, a bigger name
    _git(w.desk, "push", "-q", "origin", "refs/tags/flow--v99.0.0")
    r = _sync(w)
    assert r.returncode == 0, r.stderr
    assert "named differently" in r.stderr
    assert "tag=flow--v0.1.0" in _current(w)


def test_an_ssh_fetch_uses_only_the_deploy_key(world):
    w = world
    conf = w.home / ".config" / "lumbergh"
    (conf / "plugin-follow").write_text("repo=git@example.invalid:me/plugins.git\n")
    r = _sync(w)
    assert r.returncode == 1
    assert "no deploy key" in r.stderr
    (conf / "plugin-deploy-key").write_text("not really a key")
    fake = w.tmp / "fakebin"
    fake.mkdir(exist_ok=True)
    (fake / "ssh").write_text(f'#!/bin/sh\necho "$@" > "{w.tmp}/ssh-args"\nexit 1\n')
    (fake / "ssh").chmod(0o755)
    env = {**w.env, "PATH": f"{fake}:{os.environ['PATH']}"}
    subprocess.run([str(SYNC)], env=env, capture_output=True, text=True, timeout=60)
    args = (w.tmp / "ssh-args").read_text()
    assert "-F /dev/null" in args
    assert "IdentityAgent=none" in args
    assert "ControlPath=none" in args
    assert "BatchMode=yes" in args
    assert str(conf / "plugin-deploy-key") in args


def test_an_ssh_alias_or_agent_on_the_machine_changes_nothing(world):
    w = world
    conf = w.home / ".config" / "lumbergh"
    (conf / "plugin-follow").write_text("repo=git@github.com:me/plugins.git\n")
    (conf / "plugin-deploy-key").write_text("k")
    ssh_dir = w.home / ".ssh"
    ssh_dir.mkdir()
    (ssh_dir / "config").write_text("Host github.com\n  IdentityFile ~/.ssh/his-login-key\n")
    fake = w.tmp / "fakebin"
    fake.mkdir(exist_ok=True)
    (fake / "ssh").write_text(f'#!/bin/sh\necho "$@" > "{w.tmp}/ssh-args"\nexit 255\n')
    (fake / "ssh").chmod(0o755)
    env = {**w.env, "PATH": f"{fake}:{os.environ['PATH']}", "SSH_AUTH_SOCK": str(w.tmp / "agent")}
    r = subprocess.run(
        [str(SYNC)], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60
    )
    assert r.returncode == 1
    assert "no prompt is ever answered here" in r.stderr
    args = (w.tmp / "ssh-args").read_text()
    assert "-F /dev/null" in args  # his ~/.ssh/config, aliases and IdentityFile lines unread
    assert "IdentityAgent=none" in args
    assert "his-login-key" not in args


# -- third review: many links, HTTPS, Billy's own git config ----------------------------------


def _many_links(author, n=3000):
    d = author / "plugins" / "flow" / "links"
    d.mkdir()
    for i in range(n):
        (d / f"l{i}").symlink_to("/etc/passwd")


def test_thousands_of_links_are_still_refused(world):
    w = world
    _many_links(w.author)
    c = _release(w.author, "0.2.0")
    r = _tag(w, c, "0.2.0")
    assert r.returncode == 1
    assert "symbolic link" in r.stderr
    _git(w.desk, "fetch", "-q", "origin")
    _git(
        w.desk, "-c", "gpg.format=ssh", "-c", f"user.signingkey={w.key}",
        "tag", "-s", "flow--v0.2.0", "-m", "x", c,
    )  # fmt: skip
    _git(w.desk, "push", "-q", "origin", "refs/tags/flow--v0.2.0")
    r = _sync(w)
    assert r.returncode == 1
    assert "symbolic link" in r.stderr
    assert not (w.store / "current").exists()


def test_an_https_address_is_refused(world):
    w = world
    conf = w.home / ".config" / "lumbergh"
    (conf / "plugin-follow").write_text("repo=https://example.invalid/me/plugins.git\n")
    (conf / "plugin-deploy-key").write_text("k")
    r = _sync(w)
    assert r.returncode == 1
    assert "must be an SSH address" in r.stderr


def test_his_git_config_cannot_turn_the_fetch_into_https(world):
    w = world
    conf = w.home / ".config" / "lumbergh"
    (conf / "plugin-follow").write_text("repo=git@example.invalid:me/plugins.git\n")
    (conf / "plugin-deploy-key").write_text("k")
    (w.home / ".gitconfig").write_text(
        '[url "https://example.invalid/"]\n\tinsteadOf = git@example.invalid:\n'
    )
    fake = w.tmp / "fakebin"
    fake.mkdir(exist_ok=True)
    (fake / "ssh").write_text(f'#!/bin/sh\necho "$@" > "{w.tmp}/ssh-args"\nexit 1\n')
    (fake / "ssh").chmod(0o755)
    env = {**w.env, "PATH": f"{fake}:{os.environ['PATH']}"}
    subprocess.run([str(SYNC)], env=env, capture_output=True, text=True, timeout=60)
    assert (w.tmp / "ssh-args").exists()  # still SSH with the deploy key, not HTTPS


def test_an_executable_or_script_is_marked_in_the_summary(world):
    w = world
    assert _tag(w, w.first, "0.1.0").returncode == 0
    tool = w.author / "plugins" / "flow" / "tool"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    (w.author / "plugins" / "flow" / "helper.py").write_text("x = 1\n")
    c = _release(w.author, "0.2.0")
    r = _tag(w, c, "0.2.0", "--push")
    assert "! A plugins/flow/tool" in r.stdout
    assert "! A plugins/flow/helper.py" in r.stdout


def test_a_release_with_gitattributes_is_refused(world):
    w = world
    (w.author / ".gitattributes").write_text("plugins/** export-ignore\n")
    c = _release(w.author, "0.2.0")
    r = _tag(w, c, "0.2.0")
    assert r.returncode == 1
    assert ".gitattributes" in r.stderr


def test_a_release_with_an_unusual_file_name_is_refused(world):
    w = world
    odd = w.author / "plugins" / "flow" / "\u00e9"
    odd.mkdir()
    (odd / ".gitattributes").write_text("* export-ignore\n")
    c = _release(w.author, "0.2.0")
    r = _tag(w, c, "0.2.0")
    assert r.returncode == 1
    assert "unusual characters" in r.stderr


def test_an_https_address_with_a_user_is_refused(world):
    w = world
    conf = w.home / ".config" / "lumbergh"
    (conf / "plugin-follow").write_text("repo=https://x@example.invalid:443/me/plugins.git\n")
    (conf / "plugin-deploy-key").write_text("k")
    r = _sync(w)
    assert r.returncode == 1
    assert "must be an SSH address" in r.stderr


def test_the_copy_refuses_an_unusual_file_name_and_a_record_folder(world):
    w = world
    odd = w.author / "plugins" / "flow" / "\u00e9"
    odd.mkdir()
    (odd / "x").write_text("x")
    (w.author / ".lumbergh-release").mkdir()
    (w.author / ".lumbergh-release" / "y").write_text("y")
    c = _release(w.author, "0.2.0")
    _git(w.desk, "fetch", "-q", "origin")
    _git(
        w.desk, "-c", "gpg.format=ssh", "-c", f"user.signingkey={w.key}",
        "tag", "-s", "flow--v0.2.0", "-m", "x", c,
    )  # fmt: skip
    _git(w.desk, "push", "-q", "origin", "refs/tags/flow--v0.2.0")
    r = _sync(w)
    assert r.returncode == 1
    assert "unusual characters" in r.stderr
    assert not (w.store / "current").exists()
