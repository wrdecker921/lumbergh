"""A from-source build reads its base version from git tags -- version tags only.

Upstream tagged `alpha` after v0.22.0, so `git describe --tags` answered "alpha",
which is not a version: the check fell back to 0.0.0-dev and told a fork that
already contains v0.22.0 to "update to v0.22.0".
"""

import subprocess

import lumbergh.version_check as vc


def test_describe_only_considers_version_tags(monkeypatch):
    seen = {}

    def fake_run(cmd, **_kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="v0.22.0\n", stderr="")

    monkeypatch.setattr(vc, "__version__", "0.0.0-dev")
    monkeypatch.setattr(vc, "_effective_version", None)
    monkeypatch.setattr(vc.subprocess, "run", fake_run)

    assert vc._get_effective_version() == "0.22.0"
    assert "--match" in seen["cmd"]
    assert seen["cmd"][seen["cmd"].index("--match") + 1] == "v[0-9]*"
