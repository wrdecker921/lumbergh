---
sources:
  - backend/lumbergh/usage.py
  - backend/lumbergh/routers/usage.py
  - backend/lumbergh/caller.py
  - backend/lumbergh/tests/test_usage.py
  - frontend/src/utils/track.ts
  - local/lb-usage
  - backend/lumbergh/claude_telemetry.py
  - backend/lumbergh/routers/claude_telemetry.py
checked_against: 5f51345
---

# Usage counts and Claude telemetry

Two local records of what happens on this machine. Neither is ever sent anywhere.

## What gets used: counts only

Lumbergh counts what is used here: tabs and buttons by name, the steps of a review and of a
gripe, when a session stops working or starts waiting, that something was sent to a session,
and errors. On by default on every machine, nothing to set up.

### What is kept, and what never is

It holds event names from a fixed list, numbers, and opaque ids that only say "the same review".
Never repo, session, branch or file names, PR numbers or titles, or anything typed.

`usage.py` enforces that in `clean()`, whatever the caller passes:

- an event name must be in `EVENTS`;
- each property must be listed for that event, and be a number within its limit, a bool, or one
  of the listed words. Anything else is dropped;
- related events share a `ref`: a keyed hash of what they are about, with a random key made on
  this machine (`usage.key`);
- a backend error is filed under the route's template (`/api/sessions/{name}/prs`), checked
  against the app's own routes.

`test_usage.py` pushes such text through every way in.

### Where it lives

- `~/.config/lumbergh/usage.sqlite` (and `usage.key`). The dev sandbox keeps its own in its data
  folder; `dev-backend` does not copy prod's.
- Rows go after 180 days, or beyond 200,000 rows.

### Read it

```bash
local/lb-usage                 # the last 7 days as plain text; safe to paste
local/lb-usage --days 30
local/lb-usage --dev           # the dev sandbox's counts
local/lb-usage --file PATH     # a usage.sqlite copied from another install
```

To take the history to a new install, copy `usage.sqlite` and `usage.key` there before Lumbergh
first runs.

### Turn it off

Add `LUMBERGH_USAGE=off` to `~/.config/lumbergh/workstation.env`, then restart Lumbergh.

### Count something new

1. Add its name to `EVENTS` in `usage.py` (with its allowed properties).
2. For something the page sends, also add it to `PAGE_EVENTS` there and to
   `frontend/src/utils/track.ts`.
3. For a button, put a fixed `data-track="..."` on it. One page-wide listener picks it up.

### Limits

- It cannot see typing into tmux from a terminal outside Lumbergh's page.
- A sent "y" counts the same as a long prompt.
- `POST /api/usage` takes names from Lumbergh's own page only (`caller.only_own_page`) and gives
  nothing back. It takes at most 300 events a minute and 3000 a day from all pages together.

## Claude telemetry

Lumbergh can keep Claude Code's own OpenTelemetry metrics and events, from every Claude session
on the machine, in `~/.config/lumbergh/claude-telemetry/<YYYY-MM-DD>.jsonl` (UTC day). One line
per metric point or event, standing alone: session id, model, plan, terminal, timings, counts,
tool names, and `machine` (desktop or laptop).

### Never in the file

Whatever Claude Code sends:

- **who:** email, account and organization ids, the anonymous user id;
- **content:** prompt and reply text, tool inputs, parameters and output, error text, hook
  commands, raw API bodies, and file paths (their lengths and sizes stay).

Start-up configuration events (plugins loaded, managed settings) are dropped. Only fields on an
allowlist (`KEPT` in `claude_telemetry.py`) are written, so a field Claude Code adds later stays
out until it is added there.

### Turn it on

Add to the `env` block of `~/.claude/settings.json`, then start new Claude sessions:

```json
"CLAUDE_CODE_ENABLE_TELEMETRY": "1",
"OTEL_METRICS_EXPORTER": "otlp",
"OTEL_LOGS_EXPORTER": "otlp",
"OTEL_EXPORTER_OTLP_PROTOCOL": "http/json",
"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:8420/api/claude-telemetry"
```

Use Lumbergh's own port (8420 for prod). Leave Claude's content switches
(`OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_TOOL_DETAILS` and the like) unset.

### Turn it off

Remove those lines, or set `CLAUDE_CODE_ENABLE_TELEMETRY` to `0`. The files can be deleted any
time.

### Limits

- The endpoint takes posts from loopback only, never from a web page, and never relayed by the
  cloud tunnel or the dev page.
- With a Lumbergh password set (`LUMBERGH_PASSWORD`), Claude's posts are refused and nothing is
  kept.
- 2 MB per export, 5000 lines per export, and each day's file stops at 50 MB.

### Check it works

After a new session has run a few turns, `ls ~/.config/lumbergh/claude-telemetry/` shows today's
file, and `tail -n 1` of it shows a line with `"machine"`.

This is not Lumbergh's own startup telemetry to its cloud (`telemetry.py`, upstream), which the
dev sandbox switches off.
