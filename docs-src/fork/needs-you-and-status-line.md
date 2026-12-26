---
sources:
  - local/lb-hook
  - backend/lumbergh/hook_state.py
  - backend/lumbergh/last_reply.py
  - backend/lumbergh/routers/agent.py
  - local/statusline
checked_against: 5f51345
---

# Exact "needs you", and the status line

## Exact "needs you" from Claude Code hooks

By default Lumbergh guesses each session's state from how its pane changes. With the hook on, a
session reports exactly: `local/lb-hook` reads each Claude Code hook event and posts it to
`/api/agent/sessions/<name>/hook-event`. The server (`hook_state.py`) then trusts that over the
screen. Sessions without the hook keep the screen guess.

| hook event | state |
|---|---|
| UserPromptSubmit, PreToolUse, PostToolUse | working |
| PermissionRequest | needs you |
| Notification `permission_prompt`, `elicitation_dialog`, `elicitation_url_dialog`, `agent_needs_input` | needs you |
| Notification `idle_prompt` | idle |
| Stop | idle (or needs you, see below) |
| SessionStart, SessionEnd | forget; the screen guess applies again |

### Turn it on

```bash
install -m755 local/lb-hook ~/.local/bin/lb-hook
```

Then add this to a project's `.claude/settings.local.json` (to trial one session) or to
`~/.claude/settings.json` (every session):

```json
{
  "hooks": {
    "UserPromptSubmit":  [{ "hooks": [{ "type": "command", "command": "~/.local/bin/lb-hook", "async": true }] }],
    "PostToolUse":       [{ "hooks": [{ "type": "command", "command": "~/.local/bin/lb-hook", "async": true }] }],
    "PermissionRequest": [{ "hooks": [{ "type": "command", "command": "~/.local/bin/lb-hook", "async": true }] }],
    "Notification":      [{ "hooks": [{ "type": "command", "command": "~/.local/bin/lb-hook", "async": true }] }],
    "Stop":              [{ "hooks": [{ "type": "command", "command": "~/.local/bin/lb-hook", "async": true }] }],
    "SessionStart":      [{ "hooks": [{ "type": "command", "command": "~/.local/bin/lb-hook", "async": true }] }],
    "SessionEnd":        [{ "hooks": [{ "type": "command", "command": "~/.local/bin/lb-hook", "async": true }] }]
  }
}
```

`async: true` keeps it off Claude's critical path. The script also has a 1.5 s timeout, swallows
every error and always exits 0. `lb-update` reinstalls it on every update; by hand, re-run the
`install` line.

**Turn it off:** remove the `hooks` block. A session that stops reporting falls back to the
screen guess.

### What else the hook carries

- **Last reply.** On Stop it sends Claude's last reply (the hook's `last_assistant_message`,
  else the end of the transcript), capped at 16,000 characters, keeping the start and the end.
  The server cuts it to one plain line of at most 300 characters (`last_reply.py`) and the
  desktop details view shows it under "Worked on" with its age.
- **Review answers.** The same Stop reply is offered to the review that was sent to this session
  (see [Review and the PR queue](review-and-pr-queue.md)).
- **Scheduled work.** CronCreate, CronDelete and ScheduleWakeup calls, and the first 200
  characters of each prompt (see [Soak guard](soak-guard.md)).
- **Dev mirror.** While the dev sandbox runs, `dev-backend` writes its URL to
  `~/.config/lumbergh/hook-mirror`, and the hook copies every event there too, after the prod
  post, with a 0.5 s timeout.

### "NEEDS FROM BILLY" counts as needs you

A finished turn whose reply has a heading line "NEEDS FROM BILLY" with something after it counts
as needs you, exactly like a permission prompt, until the next prompt
(`last_reply.asks_billy`). The text may follow on the same line or below. "None", "nothing" or
"n/a" there does not count. This is the marker sessions are told to end with when they need a
decision.

### Restarts

Reported states are saved to `~/.config/lumbergh/hook_state.json` and read back at start unless
older than an hour. `LUMBERGH_HOOK_RESTORE_MAX_AGE` (seconds) changes that.

### Check it works

```bash
curl -s -X POST localhost:8420/api/agent/sessions/<name>/hook-event \
  -H 'content-type: application/json' -d '{"hook_event_name":"PermissionRequest"}'
```

The answer says `set:blocked` and the row turns to needs you. A real prompt in that session sets
it back to working.

## Status line

`local/statusline` prints one line under each Claude session:

```
model  ctx N%  branch  ~$cost  5h N%  week N%
```

A field appears only when Claude Code provides it. The cost is Claude Code's list-price
estimate, not what a subscription is billed. It needs `jq`.

### Install behind a usage logger

If `~/.claude/settings.json` runs `~/.claude/usage-logger.sh` as the status line, that logger
writes `~/.claude/usage-log.jsonl` first and then pipes the same JSON to whatever command
`~/.claude/usage-logger.prev` names:

```bash
install -m755 local/statusline ~/.claude/statusline.sh
printf '%s' "$HOME/.claude/statusline.sh" > ~/.claude/usage-logger.prev
```

Undo: `rm ~/.claude/usage-logger.prev`. The logger is not part of this repo.

### Install on its own

On a machine without that logger, point `statusLine.command` in `~/.claude/settings.json` at the
script directly.
