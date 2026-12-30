"""Claude Code hook (PreToolUse) for the PR queue's second opinions: what could reach GitHub, or
send something elsewhere, waits for a person's yes in the session's terminal.

That session reads other people's code and comments with nobody watching. Claude's own "ask"
rules only compare how a command begins, so ``git -C x push`` or ``gh -R o/r pr comment`` walk
past them; this reads the whole command. It is a guard rail, not a sandbox: a program the session
writes and runs itself can still do what this machine's user can.

Standard library only, run by path. Anything it cannot read is asked about.
"""

import json
import re
import sys

# gh that only reads.
GH_READS = {
    "pr": {"view", "diff", "checks", "list", "status"},
    "issue": {"view", "list", "status"},
    "run": {"view", "list", "watch"},
    "repo": {"view", "list"},
    "release": {"view", "list"},
    "workflow": {"view", "list"},
    "auth": {"status"},
}
GH_OPTIONS_WITH_VALUE = {"-R", "--repo", "--hostname"}
# Programs that send, or that get another, unguarded Claude or terminal to do it.
SENDS = {
    *("curl", "wget", "nc", "ncat", "socat", "ssh", "scp", "sftp", "ftp", "telnet", "rsync"),
    *("openssl", "hub", "glab", "aws", "az", "gcloud", "kubectl", "twine"),
    *("lb", "lb-send", "lb-spin", "tmux", "claude", "codex", "agy", "gemini"),
}
SENDS_ANYWHERE = [
    (r"\bgit\b[^;|&\n]*\b(push|send-pack|send-email)\b", "git push"),
    (r"\bgit\b[^;|&\n]*(://|\bgit@)", "git with an address of its own"),
    (r"\b(npm|pnpm|yarn|cargo|uv|poetry)\b[^;|&\n]*\bpublish\b", "publishing a package"),
    (r"/dev/(tcp|udp)/", "a network connection"),
]
# What only looks at its words: one of SENDS after these is something searched for or shown.
LOOKS = {"grep", "egrep", "fgrep", "rg", "cat", "head", "tail", "wc", "ls", "echo", "printf"}

# Claude's own tools that stay on this machine. Any other one asks, also one that is new.
LOCAL_TOOLS = {
    *("Read", "Grep", "Glob", "LS", "Edit", "MultiEdit", "Write", "NotebookEdit", "NotebookRead"),
    *("Bash", "BashOutput", "KillShell", "KillBash", "Monitor", "Agent", "Task", "Skill"),
    *("TaskCreate", "TaskGet", "TaskList", "TaskOutput", "TaskStop", "TaskUpdate", "TodoWrite"),
    *("ToolSearch", "AskUserQuestion", "EnterPlanMode", "ExitPlanMode", "StructuredOutput"),
}
# Connector tools named for reading (a ticket the PR mentions) are left to the user's own settings.
READ_WORDS = {"get", "list", "search", "read", "view", "find"}
WRITE_WORDS = {
    *("create", "update", "save", "delete", "remove", "add", "set", "edit", "write", "send"),
    *("post", "reply", "comment", "submit", "merge", "approve", "close", "run", "execute"),
    *("publish", "upload", "share", "request", "resolve", "mark", "move", "trigger", "fetch"),
}
# Files that decide what is asked about.
GUARDED_FILES = re.compile(r"(^|/)\.(claude|git)/|queue-guard|pr_opinion_guard")


def _reads_only(words: list[str]) -> bool:
    """Whether ``gh <words>`` is one of GH_READS."""
    plain, skip = [], False
    for word in words:
        if skip:
            skip = False
        elif word in GH_OPTIONS_WITH_VALUE:
            skip = True
        elif not word.startswith("-"):
            plain.append(word)
    if not plain:
        return bool(words) and set(words) <= {"--version", "--help"}
    return len(plain) > 1 and plain[1] in GH_READS.get(plain[0], set())


def sends(command: str) -> str | None:
    """What in a shell command could send something out, or None."""
    command = command.replace("\\\n", " ")
    for pattern, what in SENDS_ANYWHERE:
        if re.search(pattern, command):
            return what
    # Quotes split too, so what `bash -c "..."` runs is read as a command of its own. A gh option
    # in quotes then hides what gh does, and is asked about.
    for part in re.split(r"[;|&\n(){}`'\"]", command):
        words = part.split()
        if words and words[0] in LOOKS:
            continue
        # Every word, not only the first: `if gh ...`, `sudo -u me gh ...`, `GH=/usr/bin/gh`.
        for i, word in enumerate(words):
            name = re.split(r"[/=]", word.replace("\\", ""))[-1]
            if name in SENDS or (name == "gh" and not _reads_only(words[i + 1 :])):
                return " ".join([name, *words[i + 1 : i + 3]])
    return None


def _connector_reads(tool: str) -> bool:
    """Whether an MCP tool's name says it only reads: mcp__linear__get_issue, getJiraIssue."""
    name = re.sub(r"([a-z])([A-Z])", r"\1_\2", tool.rsplit("__", 1)[-1]).lower()
    words = re.split(r"[^a-z0-9]+", name)
    return bool(READ_WORDS & set(words[:2])) and not WRITE_WORDS & set(words)


def why_ask(call: dict) -> str | None:
    tool, given = call.get("tool_name") or "", call.get("tool_input") or {}
    if tool.startswith("mcp__") and _connector_reads(tool):
        return None
    if tool not in LOCAL_TOOLS:
        return f"the tool {tool or '(unnamed)'}"
    if given.get("isolation") == "remote":
        return "an agent in the cloud"
    if tool in ("Edit", "MultiEdit", "Write") and GUARDED_FILES.search(
        str(given.get("file_path") or "")
    ):
        return "changing a settings or git file"
    return sends(str(given.get("command") or ""))


def main() -> None:
    try:
        why = why_ask(json.load(sys.stdin))
    except Exception as e:
        why = f"a call this guard could not read ({type(e).__name__})"
    if why:
        answer = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": f"Lumbergh's PR queue: {why} needs your yes",
        }
        print(json.dumps({"hookSpecificOutput": answer}))


if __name__ == "__main__":
    main()
