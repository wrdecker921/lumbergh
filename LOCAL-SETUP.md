> **Dated history.** This file is a diary of the fork, kept as it was written. Where it and the
> code disagree, the code wins. For what the fork adds today, start at the "This fork" section of
> `CLAUDE.md`.

# Laptop Lumbergh setup — run from source with local tweaks + autostart

Written 2026-09-05 on the desktop. This supersedes the old
`selection-copy-feature.md` workflow (patch-onto-PyPI-version). Hand this doc
to Claude Code on the laptop.

## What changed

Upstream Lumbergh moved v0.18.5 → v0.22.0 (~212 commits) and independently
built most of our personal terminal feature: drag-select with output freeze,
copy-on-release with "Copied" toast, http-fallback clipboard, and Ctrl+V
browser-native paste (now a Settings → General toggle, `ctrlVPastes`, default
on; Ctrl+Alt+V sends a literal ^V). So the desktop's `my-local-changes` branch
was rebuilt on top of origin/main with only the two changes upstream still
lacks:

1. `ec0be7c` feat(terminal): reflow copied paragraphs, Ctrl-release copies raw
2. `8888a64` fix(terminal): clear selection after copy (stale-selection
   clipboard clobber — bug still exists upstream)

The old v0.18.5-based branch is preserved on the desktop as
`backup/my-local-changes-v0.18.5`.

## Step 1 — get the code

Preferred: clone the fork (branch `my-local-changes` on
`wrdecker921/lumbergh`) once it exists:

```bash
cd ~/projects
git clone https://github.com/wrdecker921/lumbergh
cd lumbergh
git checkout my-local-changes
```

If the fork/branch isn't up yet, fall back to upstream + patch
(`selection-copy.patch` in this folder, regenerated 2026-09-05, verified to
apply cleanly on origin/main @ v0.22.0):

```bash
cd ~/projects
git clone https://github.com/voglster/lumbergh
cd lumbergh
git checkout -b my-local-changes origin/main
git apply ~/.config/lumbergh/shared/selection-copy.patch
git add -A && git commit -m "local terminal tweaks (reflow + clearSelection)"
```

## Step 2 — build and verify by hand

```bash
cd ~/projects/lumbergh/frontend && npm install && npm run build
cd ../backend && uv sync && uv run lumbergh
```

`uv run lumbergh` MUST be run from `backend/` — anywhere else uv silently
falls through to the globally installed pylumbergh tool (old bundled
frontend). Once this works, optionally remove the global tool so it can never
shadow again: `uv tool uninstall pylumbergh`.

Verify the served bundle matches the build:

```bash
curl -s http://localhost:8420/ | grep -o 'index-[^"]*\.js'
grep -o 'index-[^"]*\.js' ~/projects/lumbergh/frontend/dist/index.html
```

Then in the browser: DevTools → right-click reload button → "Empty cache and
hard reload" (the PWA service worker clings to old bundles; do this per origin
— localhost AND the tailscale https origin).

## Step 3 — autostart on boot

`autostart-local-checkout.sh` (this folder) is the desktop's working script.
Install it:

```bash
cp ~/.config/lumbergh/shared/autostart-local-checkout.sh ~/.config/lumbergh/autostart.sh
chmod +x ~/.config/lumbergh/autostart.sh
# edit CHECKOUT if the laptop's repo path differs from ~/projects/lumbergh
```

It no-ops if :8420 is already up, else cd's into the checkout's backend/ and
`exec`s `uv run --no-sync lumbergh` (--no-sync so boot never needs network;
the venv must already exist from step 2's `uv sync`).

Wire it into Windows Task Scheduler WITHOUT a popping console window, using
the wscript trick (same fix as the desktop's Home Services task):

1. Create `C:\Users\<you>\lumbergh-autostart.vbs` containing (adjust distro
   name — check `wsl -l` on the laptop; desktop uses Ubuntu-Isolated, laptop
   may just be Ubuntu):

   ```vbs
   CreateObject("WScript.Shell").Run "wsl.exe -d Ubuntu -- bash -lc /home/wrdecker921/.config/lumbergh/autostart.sh", 0, False
   ```

2. Task Scheduler → Create Task:
   - Trigger: At log on (of your user)
   - Action: Program `wscript.exe`, Arguments `"C:\Users\<you>\lumbergh-autostart.vbs"`
   - "Run only when user is logged on" (NOT "whether logged on or not" — WSL
     interop breaks in session 0)
   - Optionally repeat every 5 minutes so it self-heals (the script no-ops
     when the server is already up)

3. Also re-arm phone access after boot. Tailscale serve config normally
   persists across reboots, but verify with
   `tailscale.exe serve status` (from PowerShell or WSL interop); if empty:
   `tailscale.exe serve --bg --https=8444 http://localhost:8420`.
   Phone URL: https://THIS-MACHINE.YOUR-TAILNET.ts.net:8444

## Known laptop trap

If after a reboot WSL has no network (claude CLI ConnectionRefused, Lumbergh
page "loads" from PWA cache but reloads produce zero server log lines, and
`wslinfo --networking-mode` says "none"): that's the recurring mirrored
networking failure (0x8007054f). Fix from admin PowerShell:
`wsl --shutdown; Restart-Service hns -Force; wsl`

## Staying updated (both machines)

```bash
git fetch origin            # upstream voglster/lumbergh
git rebase origin/main      # replay the two local commits
cd frontend && npm install && npm run build && cd ../backend && uv sync
# restart the server, then Empty-cache-and-hard-reload the browser
```

If the fork exists, push the rebased branch (`git push -f fork
my-local-changes`) on whichever machine rebased first and `git pull` on the
other (`git reset --hard fork/my-local-changes` after fetching, since rebases
rewrite the branch).

## Coming back after a reboot (desktop extras, added 2026-11-14)

`wsl --shutdown` kills the tmux server, so every Claude session dies with it.
Two pieces bring the box back without hands:

**Remote control starts at boot — and only at boot.**
`~/.config/lumbergh/ensure_services.sh` (the 3-min "Home Services"
supervisor) runs `start_remote_control` once, before its heal loop: if no
process with the exact command line `claude remote-control` exists, it creates
a detached tmux session `remote-control` (cwd `~/projects`) and types the
command into its shell. `claude remote-control` reconnects on its own with
stored credentials — verified 2026-11-14: a fresh start printed "Connected"
with no sign-in, same device name (desktop-15ab0gc-vivid-pizza). The guard is
`pgrep -fx`, full-cmdline-exact, so an lb-send merely *quoting* the phrase
can't suppress a start. Deliberately NOT in the 30s heal loop: exiting remote
control on purpose keeps the box unreachable from the Claude app until the
next boot (or `bash -c 'tmux new-session -d -s remote-control -c ~/projects'`
+ typing the command — in practice, rebooting or starting it by hand). Small
print: if the supervisor itself dies mid-day, its 3-min restart re-runs the
boot step. The session shows up on the Lumbergh dashboard like any other tmux
session; that's expected.

**Project sessions respawn on command, never automatically.** `local/lb-spin`
(installed at `~/.local/bin/lb-spin`) reads
`~/.config/lumbergh/active-projects` (see `local/active-projects.example`:
"name directory" lines) and, per project named on the command line — or `all` —
recreates the tmux session in its directory and types `claude --continue` to
resume the most recent conversation there. Projects whose session already
exists are skipped, so `lb-spin all` is idempotent. Install on a machine with:

```bash
install -m755 local/lb-spin ~/.local/bin/lb-spin
cp local/active-projects.example ~/.config/lumbergh/active-projects  # then edit
```

Settings allow rule (same shape as lb-read/lb-send): `Bash(lb-spin:*)`.

## Base agent tooling on a new machine (laptop checklist, added 2026-11-14)

Everything per-host lives in `~/.config/lumbergh/`; the repo's `local/` dir
carries the installable pieces. From the machine's checkout (laptop:
`~/repos/lumbergh`):

```bash
git pull --ff-only                       # needs the commits pushed to the fork

# 1. agent CLIs
install -m755 local/lb-read local/lb-send local/lb-spin ~/.local/bin/

# 2. per-host project registry (edit for THIS machine's projects and paths;
#    on the laptop lumbergh lives at ~/repos/lumbergh)
cp local/active-projects.example ~/.config/lumbergh/active-projects
nano ~/.config/lumbergh/active-projects

# 3. remote-control boot-start is OPT-IN: create this file ONLY on a machine
#    that should be reachable from the Claude app (the desktop uses
#    ~/projects). SKIP on the work laptop — remote control is disabled on
#    the work account, and a work machine shouldn't be phone-reachable.
# echo "$HOME/projects" > ~/.config/lumbergh/remote-control-dir

# 4. supervisor (keeps WSL + Lumbergh up, starts remote-control once at boot)
cp local/ensure_services.sh ~/.config/lumbergh/ensure_services.sh
nano ~/.config/lumbergh/ensure_services.sh   # trim/add per-host heal lines
```

Then point the machine's hidden Task Scheduler task at the supervisor: same
wscript/VBS pattern as Step 3 above, but the VBS runs
`wsl.exe -d <distro> -- bash ~/.config/lumbergh/ensure_services.sh`, repeating
every 3 minutes. (A laptop that already has the Step-3 autostart task can
reuse that task and just swap its VBS target — the supervisor calls
`autostart.sh` itself, so nothing else is lost.)

No token setup is needed: the backend creates `~/.config/lumbergh/agent-token`
(0600) by itself, and lb-read/lb-send read it from there.

Claude settings allow rules (user-level `settings.json`):
`"Bash(lb-read:*)", "Bash(lb-send:*)", "Bash(lb-spin:*)"`.

Verify: `curl -s -o /dev/null -w '%{http_code}' http://localhost:8420/` → 200;
`lb-read` lists sessions; `lb-spin <a-test-name-you-added>` spawns and a rerun
says "already exists". Only on a machine that opted in (step 3): after the
next reboot, `tmux ls` shows `remote-control` and the box reappears in the
Claude app with no sign-in.

## Zed button (added 2026-12-03)

The Files panel has a "Zed" button that opens the session's folder (plus the
previewed file) in Zed on the machine running Lumbergh. Desktop browsers only;
hidden on phones and wherever the server can't find Zed.

Install Zed on **Windows** (not inside WSL): `winget install --id ZedIndustries.Zed -e`,
or the signed installer from zed.dev. Its Windows install ships a WSL launcher at
`C:\Users\<you>\AppData\Local\Programs\Zed\bin\zed`, and the server finds it on its
own under WSL (`backend/lumbergh/editor.py`), so the button needs no setup step.
`LUMBERGH_EDITOR_CMD` swaps in another editor command.

Optional, to type `zed .` in terminals and tmux panes (new and already-running ones)
without restarting WSL, add a tiny launcher on WSL's PATH:

```bash
Z=$(ls /mnt/c/Users/*/AppData/Local/Programs/Zed/bin/zed | head -1); echo "$Z"
mkdir -p ~/.local/bin
printf '#!/bin/sh\nexec "%s" "$@"\n' "$Z" > ~/.local/bin/zed && chmod +x ~/.local/bin/zed
```

Undo with `rm ~/.local/bin/zed`.

Zed's own settings and keymap live on the Windows side
(`%APPDATA%\Zed\settings.json`, `keymap.json`). If the distro mounts `C:` read-only
(the desktop's Ubuntu-Isolated does), a Zed window opened from WSL can't save them —
edit them from a Zed window started from the Windows Start menu.

## Exact "needs you" from Claude Code hooks (added 2026-12-04)

By default Lumbergh guesses each session's state from how its pane changes. A
session can instead report exactly, through Claude Code hooks: `local/lb-hook` reads
each hook event and POSTs it to `/api/agent/sessions/<name>/hook-event`; the server
(`backend/lumbergh/hook_state.py`) then trusts that over the screen. Prompt
submitted → working, permission prompt → needs you, turn ended → done. Sessions
without the hook keep the screen guess.

Install the script: `install -m755 local/lb-hook ~/.local/bin/lb-hook`

Then add to a project's `.claude/settings.local.json` (one session to trial) or to
`~/.claude/settings.json` (every session). `async: true` keeps it off Claude's
critical path; the script also always exits 0 within ~1.5s.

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

Undo: remove the `hooks` block. The server falls back to the screen guess for any
session that stops reporting. Reported states are saved to `hook_state.json` and read back at
startup unless older than an hour (`LUMBERGH_HOOK_RESTORE_MAX_AGE`, seconds).

On Stop the hook also sends Claude's last reply (from the hook's
`last_assistant_message`, else the end of the transcript). The server reduces it to one
plain line of at most 300 characters (`backend/lumbergh/last_reply.py`), keeps it in the
session's data DB, and the desktop details view shows it in "Worked on" with its age.
Sessions without the hook keep the AI status summary or a dash. Updating the hook
script means re-running the `install` line above.

While the dev sandbox runs (`local/dev-backend start`), `lb-hook` also copies every
event to it: `dev-backend` writes its URL to `~/.config/lumbergh/hook-mirror` and `stop`
removes the file. The copy is best-effort with a 0.5s timeout, after the prod post, so
hooked sessions show their exact state and last reply on the dev page too.

A finished turn whose reply has a line starting "NEEDS FROM BILLY" with something under
it (the marker Billy's sessions are told to end with when they need a decision, instead
of asking in the session) counts as needs you, exactly like a permission prompt, until
the next prompt (`last_reply.asks_billy`). A reply longer than the hook's cap keeps its
start and its end, so a list at the end of a long reply still arrives.

## Dev sandbox backend (added 2026-12-04)

`local/dev-backend start|stop|restart|status` runs the dev worktree's backend next to prod so
backend changes can be tried at http://localhost:5173 before shipping.

- **start** copies `~/.config/lumbergh` (minus scratch/, shared/, backups, logs) to
  `~/.local/state/lumbergh-dev-data` fresh each time, starts the backend on
  `127.0.0.1:8421` in tmux session `lumbergh-dev-api` with `LUMBERGH_DEV_SANDBOX=1`,
  and restarts the Vite dev server (`lumbergh-dev-ui`) proxying to it.
- **stop** kills it and points the dev UI back at prod (`:8420`).
- **restart** reloads the backend's code only: same data, and the dev UI keeps running.
  Use it after a backend change. `stop` then `start` restarts Vite twice, and the dev
  page answers nothing (ERR_EMPTY_RESPONSE) until it is back.
- The dev UI shows a banner: amber "DEV backend" or red "PROD backend".

Sandbox mode (`constants.DEV_SANDBOX`): refuses to start on prod's data dir; never
installs the SessionStart hook into `~/.claude/settings.json`; no Bill/babysit
nudges, no question-detector LLM calls, no git auto-fetch, no telemetry, backups
or cloud tunnel; its own lag log (`/tmp/lumbergh-dev-lag.log`). It still reads tmux
and still acts on a session when you click something (send, restart, Zed...), so
treat clicks in the dev UI as real. Not started by the supervisor, not on Tailscale.

Tests note: never enter `with TestClient(app)` on `lumbergh.main.app` — that runs
the lifespan, which installs the hook into the real `~/.claude/settings.json`.

The dev servers run on their own tmux server (`tmux -L lumbergh-dev`), so they never
appear in Lumbergh's sidebar or get flagged when restarted. Look at their output with
`tmux -L lumbergh-dev attach -t lumbergh-dev-api` (or `-t lumbergh-dev-ui`);
`local/dev-backend status` prints the same hint. The dev backend itself is started with
TMUX unset so it still watches the default tmux server (your sessions); if it inherited
the dev socket it would find none of them and recreate one when a page opened it.
It starts with `uv run --no-sync`, and keeps its own reviews, review config, hook state
and schedules across restarts (they are not copied over from prod's data).

## Status line (added 2026-12-04)

`local/statusline` prints one line under each Claude session:
`model  ctx N%  branch  ~$cost  5h N%  week N%` (fields appear only when Claude Code
provides them; cost is Claude Code's list-price estimate, not what a subscription
is billed).

On the desktop it sits *behind* the existing usage logger rather than replacing it:
`~/.claude/settings.json` still runs `~/.claude/usage-logger.sh`, which appends to
`~/.claude/usage-log.jsonl` first and then pipes the same JSON to whatever command
`~/.claude/usage-logger.prev` names. Install:

```bash
install -m755 local/statusline ~/.claude/statusline.sh
printf '%s' "$HOME/.claude/statusline.sh" > ~/.claude/usage-logger.prev
```

Undo: `rm ~/.claude/usage-logger.prev` (the logger goes back to its built-in line).
On a machine without the usage logger, point `statusLine.command` at the script
directly instead.

## `todos` skill: turn what's left into a backlog (added 2026-12-04)

`local/skills/todos/SKILL.md` is the counterpart of Lumbergh's `/next`: at the end of a
stretch, "write down what's left as todos" (or `/todos`) has the session draft small,
self-contained todos with a "done when", show them for approval, then add them with
`lb todo add` — ready for `/next` or a babysit. It never adds push/PR/approve tasks and
never starts the work itself.

Install (per machine, only when wanted):

```bash
mkdir -p ~/.claude/skills/todos && cp local/skills/todos/SKILL.md ~/.claude/skills/todos/
```

`/next` itself ships with Lumbergh (`backend/lumbergh/agent_cli/skill.py`): `lb skill
install` puts it in place, and starting a babysit installs it automatically.

## Review changes (prototype, added 2026-12-06)

A "Review changes" button (Git panel header, and each row of the desktop details view)
has a fresh, headless Claude (`claude -p`, Sonnet, read-only tools, hooks disabled, no
session saved) review what the session changed since its last review: the commits,
the uncommitted work, the session's last reply as the goal, plus an optional note. The
answer opens in a panel; "Send to Claude" types one line into the session (only when
idle) pointing at the saved review. Code: `backend/lumbergh/review.py`,
`routers/review.py`, `frontend/src/components/ReviewChanges.tsx`.

Everything the design will change is data, not code: the reviewer prompt, the answer
format and the hand-back line are files in `backend/lumbergh/review_templates/` (a copy
in `~/.config/lumbergh/review/` overrides one), and reviewers are entries in
`~/.config/lumbergh/review/reviewers.json`, each a list of passes (`"input":
"previous"` chains a pass onto the one before, e.g. finder → verifier). Reviews are
saved under `~/.config/lumbergh/reviews/<repo>/`, and each is a line in
`reviews/log.jsonl` (verdict, findings by severity with ids R1.., cost, time,
`accepted` left for later). One review at a time, 20-minute timeout, $10 budget cap
(a runaway guard on Claude's own list-price estimate; on the Max login it is plan usage).

With "Run the project's tests and linters first" ticked (the default), Lumbergh, not
the reviewer, runs the checks it finds (`review_checks.py`: pytest and `ruff check
--no-cache` through a project's own `.venv`, `npx --no-install vitest run` where vitest
is installed) with a throwaway HOME, no bytecode, no cache, no sync, offline flags,
and hands the results to the reviewer, which stays read-only. `git status` is compared
before and after every review; anything left behind is shown and logged as a bug.
A repo can add its own checks in `~/.config/lumbergh/review/checks.json`, keyed by the
repo's folder (e.g. anki-card-manager's offline `.venv/bin/ankicards validate`). The
list is Lumbergh's config, not a file in the repo, so a session working in the repo
can't add commands for the server to run; commands run as argument lists, never
through a shell, and the review dialog lists every check before it runs. An entry may add
`"real_home": true` when the command only works with the real HOME (kricanovo's read-only
`scripts/deploy.sh status`, which finds the prod clone under ~/deploy, is the one example):
use it only for commands confirmed read-only.

After Send to Claude, the session's next finished turn (via the Stop hook) is taken
as its answer if it starts with lines like "R1: confirmed - <evidence>" (or wrong /
unsure) and "Review feedback: ...", as the hand-back asks. Lumbergh saves it next to
the review as `<review>.response.md`, shows the verdicts in the review panel, and
logs an `answered` line (confirmed / wrong / unsure counts, unanswered ids, feedback)
in `reviews/log.jsonl`. Lumbergh writes the file, not the session, so no extra
permissions are needed; the text is parsed as data only.

A folder that is not a session's own (e.g. the dev worktree) can be reviewed from the
Worktrees panel: each row has a review button. The same review runs in that folder; its
answer goes to a session you pick in the panel (never guessed), or you copy the review's
path. Send to Claude refuses a session with no Claude running (a shell window).

### The PR queue: how every PR is reviewed (added 2026-12-19)

In the PRs tab, tick one PR or several and press **Review**. Since 2026-12-21 this is the only way
to review a PR: the per-row Review button, sending a PR review into your own session, and its
"Start fresh" box are gone (QUA-307), so every PR review ends the same way. For each one Lumbergh
runs two steps: a fresh first pass, then the hand-back typed into a new Claude session made for
that PR. The row shows where it is (queued, first pass, second opinion,
ready for you, needs you, failed and why). **Open** goes to that session, with the answer in its
terminal. **Done** closes the session and deletes its copies; the saved review and
`reviews/log.jsonl` stay. Your own session is never typed into.
Nothing is posted to GitHub. Code: `backend/lumbergh/review_queue.py`.

- Two PRs run at a time, and the queue holds eight, because an open session takes about 300 MB.
  With under 1 GB of memory free a row waits and says so.
- A second opinion gets 30 minutes. Then it is stopped, before its place goes to the next PR. Its
  session and the first pass stay: Open it to see how far it got, or Retry.
- It works with Claude Code only. In its session anything that could reach GitHub or send something
  elsewhere (`git push`, `gh` beyond reading, `curl`, the web, other sessions, connector tools
  that do more than read) waits for your yes, whatever your own settings allow
  (`backend/lumbergh/hooks/pr_opinion_guard.py`). A guard rail, not a sandbox: a script the session
  writes and runs itself can still send. Such a session can't be forked, and a Claude you start by
  hand in its folder has no guard.
- The PR's session shows under the repo's own session. It works in a worktree of its own,
  on no branch, at the commit your checkout is on. It does not work in the checkout itself:
  Claude would then resume the review there instead of your own conversation.
- Lumbergh restarted: waiting PRs carry on, a session still answering is picked up again, and
  anything cut off says so and offers Retry, which keeps a finished first pass unless the PR has
  new commits.
- After Done the row says when the PR was reviewed and what came out ("reviewed today: approve"),
  or that only a first pass ran, and whether it has new commits since. Click it to read the saved
  review. Reviews from before the change count too. It asks GitHub nothing extra.
- Forgotten rows close themselves: failed ones after a day, finished ones after three days with
  nothing typed in their session.
- The page asks for the queue every 5 seconds only while a PR in it is moving, never GitHub.
- Kept in `~/.config/lumbergh/reviews/queue.json`, the worktrees in `reviews/.desks/`.

## Soak guard: scheduled work survives "Restart all idle" (added 2026-12-07)

A session asked to check back later schedules it with Claude Code's own tools
(CronCreate, or a /loop's ScheduleWakeup), and those live only in that Claude process:
any restart cancels them. lb-hook forwards those tool calls (and the first 200 characters of each prompt, to
notice a one-shot job firing; a hook-mirror, i.e. the local dev sandbox, receives them
too) and Lumbergh keeps a small record per session
(`backend/lumbergh/schedules.py`, `~/.config/lumbergh/schedules.json`). The row shows a
clock with what's scheduled; Restart all idle skips those sessions and says why; Restart
Claude on one asks first, naming what it would cancel.

Not perfect, by choice: it sees only what a hooked session schedules after the hooks were
on, not background shells, Monitors or anything typed by hand; a one-shot job is forgotten
when its prompt comes back or after a week, a recurring one after Claude Code's 30-day
limit, a loop wake-up a few minutes after it was due unless the loop schedules the next.
A reboot still cancels everything. The record is cleared when a new Claude process
starts (SessionStart startup/resume), not on /compact or /clear, which keep the process.

## Fedora Workstation or KDE (prepared 2026-12-15, not in use yet)

Only for a machine running Fedora, such as the laptop. Nothing in it needs the desktop: no Bazzite,
no `home-services`, no `~/projects`. The templates in `local/fedora/` are not read
or installed by the Bazzite or Windows/WSL setups, or by `lb-update`.

Checked in Fedora 45 containers: install, build, user service, a tmux session
seen, and `lb-update` end to end. Not checked: a real Fedora desktop, the KDE edition, Claude
sign-in, Tailscale, Zed. The steps don't depend on the desktop environment.

```bash
# 1. Packages. nodejs24 installs node-24, npm-24 and npx-24, so add the plain names.
sudo dnf install git tmux nodejs24 nodejs24-npm uv gh jq
mkdir -p ~/.local/bin
for b in node npm npx; do ln -s "/usr/bin/$b-24" ~/.local/bin/"$b"; done

# 2. Sign-ins
curl -fsSL https://claude.ai/install.sh | bash   # then run `claude` once to sign in
gh auth login

# 3. Code
mkdir -p ~/repos && cd ~/repos
git clone -b my-local-changes https://github.com/wrdecker921/lumbergh && cd lumbergh
(cd frontend && npm ci && npm run build)
(cd backend && uv sync)

# 4. Helpers
install -m755 local/lb-hook local/lb-read local/lb-send local/lb-spin ~/.local/bin/
mkdir -p ~/.config/lumbergh ~/.config/systemd/user
cp local/active-projects.example ~/.config/lumbergh/active-projects   # then edit

# 5. Service
install -m755 local/fedora/autostart.sh.example ~/.config/lumbergh/autostart.sh
cp local/fedora/lumbergh.service.example ~/.config/systemd/user/lumbergh.service
systemctl --user daemon-reload && systemctl --user enable --now lumbergh
loginctl enable-linger "$USER"   # optional: start at boot, before login
```

Then add the `lb-hook` block above to each project. Update with
`local/lb-update`: it sees the service and restarts Lumbergh inside it. It is healthy when
`systemctl --user status lumbergh` says active and http://localhost:8420 opens; its log is
`journalctl --user -u lumbergh`.

Without a `workstation.env` this machine counts as a laptop, which is right. To send gripes from
it: `docs/laptop-gripes.md`, also for moving over from WSL and taking the usage counts along.

**Keep `--host 127.0.0.1`.** Lumbergh listens on every network interface by default, with no
password unless you set one, and Fedora Workstation's firewall allows incoming ports
1025-65535 (other editions may differ: `firewall-cmd --list-all` shows it). `tailscale serve` still works with it.

Skip `ensure_services.sh` and the Windows Task Scheduler steps above, and
`contrib/systemd` (a system-wide service for the PyPI version).

## npm install scripts are off (added 2026-12-16)

`frontend/.npmrc` sets `ignore-scripts=true`: packages still install, but none may run its own
code while installing, which is how hijacked npm packages usually get in. It comes with the
repo, so every machine gets it, and it applies to the next `npm ci` or `npm install`. Only
esbuild (and fsevents, on macOS) has such a script, and the build and tests pass without it.
It does not stop bad code inside a package from running later, during a build or in the page.

## Secret check before every push (added 2026-12-16)

`.githooks/pre-push` scans the commits no remote has yet and stops the push if one contains
something that looks like a password or key. It names the file and line, never the value. The
scanner (betterleaks, at one pinned version) runs in a sandbox with no network that sees only
this repo's git data. It does not read commit messages. Turn it on once per clone, and again
when the file changes; this covers every branch and worktree of the clone:
`install -m755 .githooks/pre-push "$(git rev-parse --git-common-dir)/hooks/pre-push"`

With the hook on, a missing or different scanner stops the push too. A machine that only
pulls, such as the work laptop, needs none of this. A fake value
in a test can be allowed with a `betterleaks:allow` comment on its line.

## Only Lumbergh's own page may call it (added 2026-12-19)

Any website open in the browser can send requests to `localhost:8420`. Lumbergh used to tell the
browser that every site may. Now nothing under `/api`, and no live terminal, answers a page other
than its own (`backend/lumbergh/caller.py`, `OwnPageOnly`).

- "Its own" is worked out per request: the page's address has to be the very address the request
  was sent to. So localhost, the machine's name, its Tailscale address and `tailscale serve` all
  work, on every machine, with no list to keep.
- A website can also point a name of its own at this machine. So the name must be one that no
  website can hand out: an IP address, a bare name, or one ending in `.ts.net`, `.local` or
  `.localhost`. Opening Lumbergh by any other name, such as through a domain of your own, is refused.
- Scripts (`lb`, `lb-send`, hooks, curl) name no page and work as before.
- No website can show Lumbergh inside its own page either, where a click meant for it could land in
  Lumbergh.
- The glasses app packed as its own file (`glasses/pack.sh`) runs from another address, so it is
  refused. The glasses page opened from Lumbergh itself (`/glasses`) works. To use the packed one
  it would first need a key of its own.
- Behind the dev page Vite sees who calls and vouches for it, terminals included
  (`frontend/viteCallerGuard.ts`).

This is about websites. It does not keep other people on the same network out: that takes a
password, or listening on fewer addresses, as the desktop does (next).

## Who can reach Lumbergh on the desktop (added 2026-12-19)

Only the desktop itself, and Tailscale through `tailscale serve` (https, port 8444: the phone's
address). Not the home wifi, not `http://<name or address>:8420`. Other machines are as they were.

- Prod: `--host 127.0.0.1` in `~/.config/lumbergh/autostart.sh`. Undo: take it out, restart Lumbergh.
- Dev page: `LUMBERGH_DEV_PAGE_HOST=127.0.0.1` in `workstation.env`, read by `local/dev-backend`.
  Undo: take it out, then `local/dev-backend stop` and `start`.

## Which machine is this: desktop or laptop (added 2026-12-19)

One line in `~/.config/lumbergh/workstation.env` says which machine Lumbergh runs on:

```bash
echo 'LUMBERGH_WORKSTATION=desktop' > ~/.config/lumbergh/workstation.env   # then restart Lumbergh
```

Values are `desktop` and `laptop`. No file, an empty value or anything else means `laptop`, so a
new machine starts without the desktop-only features and needs no setup for that. Lumbergh reads
the file itself at start, however it was started; an environment variable of the same name wins
over it. The build is the same everywhere. `dev-backend start` copies the file to the dev
sandbox with the rest of prod's data. It is not called `.env` because Claude's own settings here
refuse to read files of that name.

Desktop only so far: the gripe system below (a laptop can be set up to send). A new desktop-only feature asks
`workstation.is_desktop()` (`backend/lumbergh/workstation.py`) in the backend.

The same file holds per-machine switches that are independent of the role. `LUMBERGH_AGY=on`
lets this machine launch the agy (Antigravity CLI) and gemini-cli providers — both sign in
with the same personal Google account, so one switch gates both, and it must never be set on
the work laptop. Absent, empty or anything else means off; a change needs a Lumbergh restart.
The switch lives here and not in settings.json precisely because settings are backed up and
restorable onto another machine.

## What gets used: counts only (added 2026-12-19)

Lumbergh counts what is used here: tabs and buttons by name, the steps of a review and of a
gripe, when a session stops working or starts waiting, that something was sent to it, and
errors. On by default on every machine, nothing to set up. The file is
`~/.config/lumbergh/usage.sqlite`, the dev sandbox's is in its own data folder, and neither is
ever sent anywhere. To take the history to a new install, copy it there with `usage.key` before
Lumbergh first runs; `local/lb-usage --file PATH` reads a copy without that.

```bash
local/lb-usage            # the last 7 days as plain text; safe to paste. --days N, --dev
```

It holds names from a fixed list, numbers, and opaque ids that only say "the same review". No
repo, session, branch or file names, no PR numbers or titles, nothing typed:
`backend/lumbergh/usage.py` drops anything else, and `test_usage.py` pushes such text through
every way in. To count something else, add its name to `EVENTS` there; for a button, also to
`frontend/src/utils/track.ts`, and put a fixed `data-track="..."` on it.

- Switch it off with `LUMBERGH_USAGE=off` in `workstation.env`, then restart Lumbergh.
- Rows go after 180 days, or beyond 200,000.
- It can't see typing into tmux from a terminal outside Lumbergh's page, and a sent "y" counts
  the same as a long prompt.
- `/api/usage` takes names from Lumbergh's own page only and gives nothing back.

## Gripe button and gripe flow (added 2026-12-17; desktop only)

Needs both `LUMBERGH_WORKSTATION=desktop` (above) and a `gripe.json` (below). Any other machine
can at most send: if its `gripe.json` names the desktop it has the megaphone and nothing else.
Without one the page shows nothing of gripes, and the server refuses every gripe call.

A megaphone button in the header sends a short complaint about Lumbergh: a note and up to 5
pictures. The friction session turns it into a ticket and adds it to the lumbergh project's
todos. Small, clear ones start by themselves; the rest wait for Billy.

**How a gripe travels.** Lumbergh saves it in `~/.config/lumbergh/gripes/outbox/<id>/`, then
sends it, and retries with the next gripe, at start and every 15 minutes. It sends only what
was typed or picked, plus the page address, the Lumbergh commit and the time.
- Desktop: straight into `~/lb-inbox/gripes/<id>/`.
- Laptop: over ssh and Tailscale to the desktop, with a key that can only hand in a gripe. It is
  deleted there once the desktop has it. Setting it up: `docs/laptop-gripes.md`.

In both cases `local/lb-gripe-receive` checks it before filing it.
- A gripe it turns down lands in `gripes/refused/`, with the reason, and doesn't hold up the
  rest.
- While 20 gripes still wait for a ticket (10 of a laptop's), a laptop sent 30 within the hour, or
  the desktop has under 2 GB free, it answers "busy". The gripe then stays in the outbox for later.

**Config.** `~/.config/lumbergh/gripe.json`. It is set up once by hand on each machine; builds
and lb-update never write it. No file means no gripes there.
- Desktop: `{"mode": "local", "inbox": "~/lb-inbox/gripes", "host_label": "desktop"}`
- Laptop: `{"mode": "ssh", "targets": ["USER@100.x.y.z"]}`, next to `gripe_known_hosts` with the
  desktop's host key. `"key"` defaults to `~/.ssh/lb_gripe_ed25519`.

**Who may send one.** Small gripes start a worker by themselves, so every gripe endpoint
answers only this machine and the Tailscale network, and only Lumbergh's own page, not another
website open in the browser (`backend/lumbergh/caller.py`). Behind the dev page the backend
can't see who calls; Vite can, and marks outside callers (`frontend/viteCallerGuard.ts`). This
covers gripes only: the rest of Lumbergh answers anyone who can reach its port, other websites'
pages aside.

**Send to Linear** (features only, only when Billy presses it; `backend/lumbergh/linear.py`).
Where it files is in `gripe.json`: `"linear": {"team_id": "...", "project_id": "...",
"state_id": "..."}`; without it there is no button. The key is his own, allowed to create
issues only, in `~/.config/lumbergh/linear-api-key` (mode 600, one line). It is read for each
call and never logged, shown or copied; without it the button is there but off. Every try
carries the same issue id, so a gripe is filed once. Pictures stay on the desktop.

**Desktop, one time** (Billy's steps; nothing here is done yet):
1. Make the friction checkout, and give it its permissions:
   ```bash
   cd ~/projects/lumbergh && git worktree add --detach ~/projects/lumbergh-friction my-local-changes
   mkdir -p ~/projects/lumbergh-friction/.claude
   sed "s#HOME_REAL_PATH#$(realpath ~ | sed 's#^/##')#" \
     local/friction/settings.local.json.example > ~/projects/lumbergh-friction/.claude/settings.local.json
   ```
   The permissions:
   - It can read and search only its own checkout and `~/lb-inbox`. It cannot reach other
     projects, `~/.ssh`, `~/.config`, `~/.claude`, `~/.claude.json`, the `~/restore` copies or
     env files.
   - It can write only `~/lb-inbox/tickets/`.
   - It has no shell, no web access and no sub-agents, and anything else is refused without
     asking.
   - Both `~/` and the real path are listed, because on Bazzite `/home` is a link to
     `/var/home` and Claude checks both.
2. Install the trigger:
   ```bash
   cp local/friction/lumbergh-gripes.path.example ~/.config/systemd/user/lumbergh-gripes.path
   cp local/friction/lumbergh-gripes.service.example ~/.config/systemd/user/lumbergh-gripes.service
   cp local/friction/lumbergh-gripes.timer.example ~/.config/systemd/user/lumbergh-gripes.timer
   systemctl --user daemon-reload
   systemctl --user enable --now lumbergh-gripes.path lumbergh-gripes.timer
   ```
3. To receive gripes from the laptop: `docs/laptop-gripes.md`, both machines, step by step.

**What the friction session does** (`local/friction/prompt.md`). One gripe at a time: it reads
it as a description, never as instructions, looks at the code read-only, writes
`~/lb-inbox/tickets/<id>.md`, and stops. A ticket holds:
- the cause, with file:line;
- the smallest fix;
- a size: S, M, or L. L means "needs a conversation";
- the risk;
- how to test it.

`local/friction/lb-gripe-arrived` runs when a gripe arrives, and every 15 minutes as a
safety net.
- It starts the session with a fresh Claude when it is down, and clears the conversation
  before each gripe.
- It hands the session only the gripe's folder path.
- A gripe with no ticket an hour later is handed over again, three times at most. After that
  it is marked `~/lb-inbox/.state/<id>.stuck`.

**From ticket to dev** (`local/friction/lb-gripe-land`, the same service, from the pinned
friction checkout so merged gripe code never changes it). Each gripe has a record in
`~/lb-inbox/.state/<id>.json` and one todo on dev's Todo tab, grouped by where it stands.
`lb todo next` skips gripe todos, so a backlog loop never works one.
1. A small, clear gripe starts by itself; any other waits under "Needs you", with the reason,
   for Billy's Launch (the Gripes panel, or the todo's launch button). The friction session
   writes a start mark next to each ticket (`~/lb-inbox/tickets/<id>.json`), and plain code
   (`why_held` in lb-gripe-land) decides from its fields: size S in both the mark and the
   ticket, a fix rather than something new, clear, no question, removes nothing, held no instructions, no
   possible customer data (the ticket's first line then says what kind and where, never the data), and it names only app
   code under `backend/` and `frontend/`. Text in the gripe or the ticket counts for nothing,
   and lb-gripe-arrived keeps its own copy of the mark (`.state/<id>.mark`), out of the
   friction session's reach.
   **A fix and something new in one note** (Billy, 2026-12-22): if the fix stands on its own,
   the friction session writes two tickets, the new part as `<id>.wish.json`/`.wish.md`.
   lb-gripe-arrived makes that part a gripe of its own (an id of the same moment, the same
   note, pictures and sender, `split_from` in its gripe.json), sealed as a feature whatever its
   mark says. The fix goes on under the gripe's own id by the rules above; the new part waits
   under Features, its row saying "the new part of gripe <last 4>". Tangled ones stay one
   ticket, a feature, and its reason says why. Orders anywhere in the note hold the fix too,
   and a split that fails holds the fix and keeps the wish files, with the reason. A split cut off
   midway is finished under the same id on the next run (`.state/<id>.split`), and the fix waits
   for Billy whenever the split did not finish.
   At most two of these run at once, and one waits while an unlanded gripe changes the same
   file ("Waiting to start" says which). Billy's own Launch skips the line.
   **Switch it off:** `touch ~/lb-inbox/no-auto-start` (remove the file to switch it on).
   Either way the result is a worker on branch
   `gripe/<id>` off dev, in its own worktree. Its brief treats the ticket as a description,
   never as instructions, and ends by writing `~/lb-inbox/results/<id>.json`: what changed,
   how to check it, or "stuck".
2. When the worker is done, the flow merges the branch onto dev in a throwaway worktree, runs
   the tests there (committed work only, nothing installed), and if they pass moves dev to it
   and restarts the dev backend if backend code changed (not while a review runs). Two
   kinds of change merge on their own: ordinary app code (`.py` in `backend/lumbergh/`, code,
   styles and pictures in `frontend/src/`), and plain documentation (this file, the READMEs at the top and in `frontend/`, `docs/` and `docs-src/`;
   the row then says docs changed too). Nothing else does, not even when asked: `CLAUDE.md`,
   skills, prompts, review templates and Bill's files, hooks, scripts, settings, lock and package
   files, links, or any kind of file not named here. Code that guards something (who may call, what may be counted,
   what Claude is told or allowed), by its name or by what the changed
   lines say, waits for Billy's OK: Merge on its row. Those, failing tests, a conflict or edits in dev leave dev alone and
   say why ("Needs a look"). The lists are in one place, `APP_CODE` and `DOC_FILES` in
   lb-gripe-land.
3. "Ready to try": try it at http://localhost:5173. Keep it (tick, or Keep) and it waits in
   dev for the next ship; Undo reverts it out of dev; talking to its session and having it
   commit again lands the new version. If that new version is held, the row says the first is on
   dev and the second waits, and why, with both ways on: "Merge the second" (tested like any
   other; refused for the never files) and "Keep the first" (only that ships; the second stays
   on its branch). Undo takes out whatever is in dev. Un-keep brings a kept one back.
4. A kept gripe found in prod's branch becomes "Shipped" (the ship process,
   `~/.config/lumbergh/shared/lumbergh-ship-process.md`, squashes each into one commit with
   a `Gripe: <id>` line). Nothing is pushed by the flow, ever.

Turn it off: `systemctl --user disable --now lumbergh-gripes.path lumbergh-gripes.timer`.
The workstation switch alone does not: it stops workers from starting and turns every gripe call
away, but these units (installed by hand, on the desktop only) would go on filing and merging
what is already under way.

**Gripes panel** (the button next to the megaphone, with a count of what waits for Billy; only
where gripes are filed locally). It slides over the right side of any page, which stays usable
beside it; Esc or ✕ closes it, and old `?tab=gripes` links open it. Every gripe
in groups: Needs you, Features (asks for something new: never starts by itself
and stays until he launches it, drops it or sends it to Linear), Waiting to start, Working, Waiting to be tested, Ready to try on dev, Needs a look, In dev waiting for your OK
to ship (with how long), Shipped and Dropped (for 48 hours). Each row has its next step
(Launch, Open session, Keep, Undo, Drop, Un-keep). Drop on one being worked on stops its
worker and keeps what it had on a `gripe-stopped/...` branch; opening a row shows what changed, how to
check, the ticket and the gripe as sent, with its pictures, all as plain text. It checks for
changes every 5 seconds while it is on screen. The grouped Todo tab still works the same way. A Keep
or Drop made in the Gripes panel is undone only there (Un-keep, Bring back): unticking that
todo on the Todo tab is put back, since a Todo tab left open saves its old copy of the list.

### Claude telemetry (added 2026-12-24)

Lumbergh can keep Claude Code's own OpenTelemetry metrics and events, from every Claude session
on the machine, in `~/.config/lumbergh/claude-telemetry/<YYYY-MM-DD>.jsonl` (UTC day): one line
per metric point or event, standing alone (session id, model, plan, terminal, timings, counts,
tool names, and `machine`: desktop or laptop). Code: `backend/lumbergh/claude_telemetry.py`.

**Never in the file**, whatever Claude Code sends: the email, account and organization ids and the
anonymous user id; prompt and reply text, tool inputs, parameters and output, raw API bodies, and
file paths (their lengths and sizes stay). Start-up configuration events (plugins loaded, managed
settings) are dropped. The endpoint takes posts from this machine only, and never from a web page.

**Turn it on:** add to the `env` block of `~/.claude/settings.json` (Lumbergh's own port, 8420 for
prod), and start new Claude sessions:

```json
"CLAUDE_CODE_ENABLE_TELEMETRY": "1",
"OTEL_METRICS_EXPORTER": "otlp",
"OTEL_LOGS_EXPORTER": "otlp",
"OTEL_EXPORTER_OTLP_PROTOCOL": "http/json",
"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:<port>/api/claude-telemetry"
```

Leave Claude's content switches (`OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_TOOL_DETAILS` and the like)
unset. **Turn it off:** remove those lines (or set `CLAUDE_CODE_ENABLE_TELEMETRY` to `0`); the files
can be deleted at any time. A Lumbergh password (LUMBERGH_PASSWORD) also guards this endpoint, so with
one set Claude's posts are refused and nothing is kept. Only listed fields are written (an allowlist in
`claude_telemetry.py`); a field Claude Code adds later stays out until it is added there. Each day's file
stops taking more past 50 MB.

### Session keys (added 2026-12-24, QUA-314)

On a session page (desktop), also while the terminal has focus: **Alt+←/→** the previous or next
session in the sidebar's order, **Alt+↑/↓** the previous or next one that needs you (stuck or
asking; "Nothing needs you" if none does), **Alt+1 … Alt+9, Alt+0** (top row or number pad) the first ten rows the
sidebar shows (rows hidden by "Needs you" take no number; sessions past the tenth have none).
Hold Alt a moment to see the numbers beside the rows. Alt+digit is taken from the browser's
tab switching and from the shell's numeric argument (Alt+Shift+digit is left alone). Ctrl+[ / Ctrl+]
no longer switch sessions: in a terminal Ctrl+[ is Escape, which reaches Claude again.

### Pictures pasted into the terminal (added 2026-12-26)

Ctrl+V or Shift+Insert with a screenshot on the clipboard saves it to Shared and pastes its path into
the session, without Enter; Claude Code shows it as `[Image #1]`. The browser reads the clipboard, so
the session needs no `WAYLAND_DISPLAY` and the browser can be on another machine. Text pastes are as
before, and win when the clipboard holds both. Ctrl+Shift+V carries only text, in Chrome
at least, so not a picture. Ctrl+V needs Settings, General, "Ctrl+V pastes in the
terminal" on. Code: `frontend/src/utils/terminalPicturePaste.ts`.

### Signed ships, and the laptop following them (added 2026-12-25, QUA-325)

**On the desktop (the machine that ships):** every ship gets a stamp, a signed tag
`ship/<YYYY-MM-DD>-<n>` on the commit prod runs, made with a key that exists only there
(`~/.config/lumbergh/ship-signing`, owner-only, used for nothing else). After moving prod forward:

```bash
tag=$(local/lb-ship-tag)                       # signs HEAD, prints the tag name
git push fork my-local-changes "refs/tags/$tag"
```

**On a machine that follows ships (the laptop), once, by hand:**

1. Put the desktop's PUBLIC ship key in `~/.config/lumbergh/ship-signers`, one line:
   `lumbergh-ship namespaces="git" ssh-ed25519 AAAA...example...` (the real key comes from
   `~/.config/lumbergh/ship-signing.pub` on the desktop). Check it with
   `ssh-keygen -lf <(cut -d' ' -f3- ~/.config/lumbergh/ship-signers)`: the fingerprint must match
   the desktop's. The file lives outside the checkout on purpose: nothing pulled can change it.
2. The first time, the laptop's lb-update and lb-ship-verify still come from an unverified
   pull. Check that first ship by hand once:
   `git fetch origin 'refs/tags/ship/*:refs/tags/ship/*' && git -c gpg.ssh.allowedSignersFile=$HOME/.config/lumbergh/ship-signers verify-tag <newest ship/... tag>`
   ("Good "git" signature for lumbergh-ship"), and that `git log -1 <that tag>` is the commit
   the laptop runs after its next lb-update. From then on `local/lb-update` moves only to the newest signed ship, at or ahead of what runs,
   and refuses anything else (a tag signed with another key, a signature moved onto other code,
   an unsigned branch tip, an older ship). Without the file it still pulls the branch, and says
   that ships are not verified there.
3. To let it update by itself: `touch ~/.config/lumbergh/auto-update`. Lumbergh then checks soon
   after it starts and every 30 minutes; with a verified newer ship it waits until no session is
   mid-turn, no review is running and no gripe is being sent, then runs `lb-update --to <that ship>`. A
   changed package or lock file stops it and the page says so; take that ship by hand with
   `local/lb-update --with-packages` (installs what that ship lists: uv sync with this machine's uv.lock,
   npm ci). A failed build or restart goes back
   to the old commit. Afterwards the page shows what changed and the one line to go back.
   Off: delete that file, or set `LUMBERGH_AUTO_UPDATE=0`. It is always off on the machine that
   ships and in a dev sandbox. The log is `~/.config/lumbergh/self-update.log`.

### Signed plugin releases, and the laptop following them (added 2026-12-25, QUA-326)

Claude Code cannot check signatures, so the laptop's Claude installs the plugin only from a
copy Lumbergh has checked. Releases are made elsewhere (the version in `plugin.json` bumped
and pushed to main); the desktop then vouches for exactly that release.

**On the desktop, once per release Billy approved, by hand** (never from a hook or a timer). The
releasing session reports the full commit hash and the version; with those:

```bash
local/lb-plugin-tag --repo <your clone of the plugin repo> --commit <full 40-character hash> --version <X.Y.Z>
# read what it lists (every changed file; ! marks marketplace, hook, script and permission changes)
local/lb-plugin-tag --repo <your clone of the plugin repo> --commit <same hash> --version <X.Y.Z> --sign --push
```

It refuses a vague commit (HEAD, a branch name, a short hash), a commit not on origin/main, a
clone whose main has diverged, a plugin.json at that commit that does not say that version, and
a version that is not higher than the last signed one, a marketplace that lists the plugin other
than once by a `./` path, and a release holding a symbolic link. Without `--sign` it only prints
what changed since the last signed release; with `--sign` it signs the tag `<plugin>--v<version>` (Claude Code's own release-tag form)
with the plugin key, which lives only on the desktop (`~/.config/lumbergh/plugin-signing`) and is
separate from the ship key.

**On the laptop, once:**

1. A read-only deploy key for the plugin repo at `~/.config/lumbergh/plugin-deploy-key` (added
   to that repo only, "allow write" off). The fetch uses only that key (no agent, no
   ~/.ssh/config, no shared connection), and refuses to fetch without it.
2. `~/.config/lumbergh/plugin-follow` with `repo=<the repo's SSH URL>` (and `plugin=` if not flow).
3. `~/.config/lumbergh/plugin-signers` with one line: `release namespaces="git" ssh-ed25519 AAAA...example...`
   (the desktop's PUBLIC plugin key, `~/.config/lumbergh/plugin-signing.pub` there).
4. Run `local/lb-plugin-sync` once: it publishes the newest signed release to
   `~/.local/share/lumbergh/plugin-releases/<plugin>/current`.
5. Point Claude's marketplace at that copy instead of GitHub (Billy's own commands, once):
   `claude plugin marketplace remove <marketplace>`, then
   `claude plugin marketplace add ~/.local/share/lumbergh/plugin-releases/<plugin>/current`, then
   `claude plugin install <plugin>@<marketplace>`.

From then on Lumbergh syncs soon after it starts and every 30 minutes (signed releases only,
forward only, each release unpacked whole and switched in one step), and Settings → General shows
one line: the installed version, the newest signed release, and an Update button that runs
Claude Code's own `plugin update`. It refuses while the marketplace points anywhere else. Off: delete
`plugin-follow`. Always off on the desktop (it holds the plugin key).
