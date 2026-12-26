---
sources:
  - backend/lumbergh/schedules.py
  - backend/lumbergh/routers/agent.py
  - backend/lumbergh/routers/sessions.py
  - local/lb-hook
  - frontend/src/components/RestartAllIdleButton.tsx
  - frontend/src/components/RestartClaudeButton.tsx
checked_against: 5f51345
---

# Soak guard: scheduled work survives "Restart all idle"

A session asked to check back later schedules it with Claude Code's own tools: `CronCreate`, or a
`/loop`'s `ScheduleWakeup`. Those live only inside that Claude process, so any restart cancels
them without a word. The soak guard keeps a small record so restarts can skip or ask first.

## What it does

- `lb-hook` forwards `CronCreate`, `CronDelete` and `ScheduleWakeup` tool calls, and the first
  200 characters of each prompt (to notice a one-shot job firing).
- Lumbergh keeps a record per session in `~/.config/lumbergh/schedules.json`
  (`schedules.py`).
- The session row shows a clock with what is scheduled.
- **Restart all idle** skips those sessions and says why.
- **Restart Claude** on one of them asks first, naming what it would cancel. Without your
  confirm the server answers 409 ("restarting would cancel work this session scheduled").

## Turn it on

It needs the hooks from [Exact "needs you"](needs-you-and-status-line.md), with `PostToolUse`,
`UserPromptSubmit` and `SessionStart` among them. Nothing else to set. It only sees what a session
schedules after the hooks were on.

## What it forgets, and when

| kind | forgotten |
|---|---|
| one-shot cron job | when its prompt comes back as the session's next prompt, or after 7 days |
| recurring cron job | after 30 days (Claude Code's own limit) |
| loop wake-up | 5 minutes after it was due, unless the loop schedules the next one |
| everything for a session | when a new Claude process starts (SessionStart `startup` or `resume`) |

`/compact` and `/clear` keep the same process, so they keep the record.

## What it does not see

Not perfect, by choice:

- background shells, Monitors, or anything typed into a terminal by hand;
- sessions without the hook;
- a reboot still cancels everything.

## Check it works

In a hooked session, ask Claude to schedule a one-shot check in an hour. The row shows a clock,
and `GET /api/sessions/<name>/restart-agent` (the availability check) lists it under
`scheduled`.
