---
sources:
  - local/dev-backend
  - backend/lumbergh/constants.py
  - backend/lumbergh/main.py
  - backend/lumbergh/stall_watchdog.py
  - local/lb-hook
checked_against: 8cfeda5
---

# Dev sandbox backend

`local/dev-backend start|stop|restart|status` runs the dev worktree's backend next to prod, so a
backend change can be tried at `http://localhost:5173` before it ships.

| command | does |
|---|---|
| `start` | copies prod's data to the sandbox folder, starts the dev backend on `127.0.0.1:8421`, restarts the dev UI to proxy to it, writes the hook mirror |
| `stop` | stops it, removes the hook mirror, points the dev UI back at prod (`:8420`) |
| `restart` | reloads the backend's code only: same data, dev UI left running. Use it after a backend change |
| `status` | running or stopped, and how to see the logs |

`stop` then `start` restarts Vite twice, and the dev page answers nothing (ERR_EMPTY_RESPONSE)
until it is back. Prefer `restart`.

The dev UI shows a banner: amber "DEV backend" or red "PROD backend".

## Paths and settings

| what | default | override |
|---|---|---|
| dev worktree | `~/projects/lumbergh-dev` | `LUMBERGH_DEV_TREE` |
| data copy | `~/.local/state/lumbergh-dev-data` | `LUMBERGH_DEV_DATA` |
| backend port | 8421 | `LUMBERGH_DEV_PORT` |
| who can open the dev page | every network | `LUMBERGH_DEV_PAGE_HOST=127.0.0.1` in `workstation.env` |

### What is copied on start

`~/.config/lumbergh` is copied fresh each time, except: `scratch/`, `shared/`, backups, logs,
`hook-mirror`, `reviews/`, `review/`, `hook_state.json`, `schedules.json`, `gripe.json`,
`gripes/`, `linear-api-key`, `usage.*` and `claude-telemetry/`. So the sandbox keeps its own
reviews, review config, hook state and schedules across restarts, has no gripes, and counts
usage in its own file. `workstation.env` is copied.

## What sandbox mode changes

With `LUMBERGH_DEV_SANDBOX=1` (`constants.DEV_SANDBOX`):

- it refuses to start on prod's data folder;
- it never installs the SessionStart hook into `~/.claude/settings.json`;
- the idle monitor only observes: no nudges, no question-detector LLM calls;
- no git auto-fetch, no backups, no startup telemetry, no cloud tunnel;
- automatic updates and plugin syncing are off;
- its own lag log, `/tmp/lumbergh-dev-lag.log`.

It still reads tmux and still acts on a session when you click something (send, restart, Zed).
**Treat clicks in the dev UI as real.** It is not started by the supervisor and not on Tailscale.

## tmux

The dev servers run on their own tmux server (`tmux -L lumbergh-dev`), so they never show in
Lumbergh's sidebar. To see their output:

```bash
tmux -L lumbergh-dev attach -t lumbergh-dev-api    # or -t lumbergh-dev-ui
```

The dev backend itself starts with `TMUX` unset, so it still watches the default tmux server
(your sessions). It starts with `uv run --no-sync`.

## Hooks reach the sandbox too

While it runs, `~/.config/lumbergh/hook-mirror` holds its URL and `lb-hook` copies every event
there after the prod post (0.5 s timeout). Hooked sessions show their exact state and last reply
on the dev page as well.

## Tests

Never enter `with TestClient(app)` on `lumbergh.main.app`: that runs the lifespan, which
installs the hook into the real `~/.claude/settings.json`.

## Check it works

```bash
local/dev-backend start
curl -s 127.0.0.1:8421/api/sandbox        # {"sandbox": true, "dataDir": "..."}
local/dev-backend status
```
