---
sources:
  - local/lb-update
  - local/ensure_services.sh
  - local/lb-spin
  - local/lb-read
  - local/lb-send
  - local/lb-hook
  - local/active-projects.example
  - local/fedora/autostart.sh.example
  - local/fedora/lumbergh.service.example
  - local/skills/todos/SKILL.md
  - backend/lumbergh/agent_token.py
  - backend/lumbergh/cli.py
  - frontend/.npmrc
checked_against: 5f51345
---

# Setup: desktop, laptop and a new machine

This fork runs from source: a checkout of the fork's `my-local-changes` branch, built locally,
started by a small `autostart.sh`. Per-machine settings live in `~/.config/lumbergh/`; the
repo's `local/` folder carries the installable pieces.

| machine | checkout | started by |
|---|---|---|
| desktop (Linux) | `~/projects/lumbergh` | a systemd user service on the desktop runs `ensure_services.sh`, which keeps `autostart.sh` up (the unit itself is not in the repo) |
| laptop, Fedora | `~/repos/lumbergh` | `lumbergh.service`, a systemd user service from `local/fedora/` |
| laptop, WSL | `~/repos/lumbergh` | Windows Task Scheduler runs `ensure_services.sh` through a hidden VBS wrapper |

## Get the code and build it

```bash
git clone -b my-local-changes https://github.com/<you>/lumbergh && cd lumbergh
(cd frontend && npm ci && npm run build)
(cd backend && uv sync)
cd backend && uv run lumbergh --host 127.0.0.1
```

- `uv run lumbergh` must run from `backend/`. Anywhere else uv may fall through to a globally
  installed `pylumbergh` tool with an old bundled frontend. Remove that with
  `uv tool uninstall pylumbergh`.
- `npm ci` runs no install scripts and refuses packages younger than 7 days
  (`frontend/.npmrc`, see [Security](security.md)).
- Keep `--host 127.0.0.1`: the default is every interface, with no password.

Check the served bundle matches the build:

```bash
curl -s http://localhost:8420/ | grep -o 'index-[^"]*\.js'
grep -o 'index-[^"]*\.js' frontend/dist/index.html
```

Then in the browser: DevTools, right-click reload, "Empty cache and hard reload". The PWA's
service worker holds on to old bundles. Do it per origin: localhost and the Tailscale one.

## Autostart

`~/.config/lumbergh/autostart.sh` starts Lumbergh. `lb-update` reads its `CHECKOUT=` line to know
it may restart this checkout, so keep that line. The Fedora template:

```bash
CHECKOUT="$HOME/repos/lumbergh"
cd "$CHECKOUT/backend"
exec uv run --no-sync lumbergh --host 127.0.0.1
```

`--no-sync` means boot never needs the network; the venv must exist from `uv sync`.

### Fedora

```bash
# 1. packages; nodejs24 installs node-24, npm-24 and npx-24, so add the plain names
sudo dnf install git tmux nodejs24 nodejs24-npm uv gh jq
mkdir -p ~/.local/bin
for b in node npm npx; do ln -s "/usr/bin/$b-24" ~/.local/bin/"$b"; done
# 2. sign-ins
curl -fsSL https://claude.ai/install.sh | bash     # then run `claude` once to sign in
gh auth login
# 3. code: clone and build into ~/repos/lumbergh (above)
# 4. helpers
install -m755 local/lb-hook local/lb-read local/lb-send local/lb-spin ~/.local/bin/
mkdir -p ~/.config/lumbergh ~/.config/systemd/user
cp local/active-projects.example ~/.config/lumbergh/active-projects   # then edit
# 5. service
install -m755 local/fedora/autostart.sh.example ~/.config/lumbergh/autostart.sh
cp local/fedora/lumbergh.service.example ~/.config/systemd/user/lumbergh.service
systemctl --user daemon-reload && systemctl --user enable --now lumbergh
loginctl enable-linger "$USER"     # optional: start at boot, before login
```

The unit has `Restart=always` and `KillMode=process`, so restarting Lumbergh never kills the
tmux sessions it started. Healthy: `systemctl --user status lumbergh` says active and
`http://localhost:8420` opens. Log: `journalctl --user -u lumbergh`.

Skip `ensure_services.sh`, the Task Scheduler steps and `contrib/systemd` (a system-wide service
for the PyPI version) on Fedora. Checked in Fedora 45 containers only: install, build, user
service, a tmux session seen, and `lb-update` end to end. Not checked on a real Fedora desktop.

### WSL (Windows)

1. `install -m755 local/ensure_services.sh ~/.config/lumbergh/ensure_services.sh` and trim its
   heal lines to what this machine runs.
2. Create a VBS file that runs the supervisor hidden (check the distro with `wsl -l`):
   ```vbs
   CreateObject("WScript.Shell").Run "wsl.exe -d <distro> -- bash -lc ~/.config/lumbergh/ensure_services.sh", 0, False
   ```
3. Task Scheduler, Create Task: trigger "At log on", action `wscript.exe "<path to the .vbs>"`,
   "Run only when user is logged on" (WSL interop breaks in session 0), repeat every 3 minutes.

`ensure_services.sh` takes a lock so only one runs, then loops every 30 s and restarts
Lumbergh if `:8420` does not answer.

## Agent tooling on a new machine

```bash
install -m755 local/lb-read local/lb-send local/lb-spin local/lb-hook ~/.local/bin/
cp local/active-projects.example ~/.config/lumbergh/active-projects   # "name  directory" lines
```

Claude allow rules in `~/.claude/settings.json`: `"Bash(lb-read:*)", "Bash(lb-send:*)",
"Bash(lb-spin:*)"`. No token setup: the backend creates `~/.config/lumbergh/agent-token`
(mode 600) by itself, and the scripts read it.

Then, as wanted:

- the hooks: [Exact "needs you"](needs-you-and-status-line.md);
- `workstation.env` on the desktop only: [Which machine](keyboard-and-machines.md);
- ship following on the laptop: [Ships and updates](ships-and-updates.md);
- gripes from the laptop: [Gripes](gripes.md#from-the-laptop);
- the secret check on a machine that pushes: [Security](security.md).

**Check:** `curl -s -o /dev/null -w '%{http_code}' http://localhost:8420/` gives 200, `lb-read`
lists sessions, `lb-spin <test-name>` spawns and a second run says "already exists".

### The todos skill

`local/skills/todos/SKILL.md` is the counterpart of `/next`: "write down what's left as todos" (or
`/todos`) drafts small todos with a "done when", shows them for approval, then adds them with
`lb todo add`. It never adds push, PR or approve tasks and never starts the work. Install per
machine, only when wanted:

```bash
mkdir -p ~/.claude/skills/todos && cp local/skills/todos/SKILL.md ~/.claude/skills/todos/
```

`/next` itself ships with Lumbergh: `lb skill install`, or starting a babysit, puts it in place.

## Coming back after a reboot

A reboot (or `wsl --shutdown`) kills the tmux server and every Claude session with it.

**Remote control starts at boot, and only at boot.** `ensure_services.sh` runs
`start_remote_control` once, before its heal loop, and only if
`~/.config/lumbergh/remote-control-dir` exists (its first line is the folder). If no process with
the exact command line `claude remote-control` runs, it makes a tmux session `remote-control` and
types the command. Exiting remote control on purpose keeps the box unreachable from the Claude
app until the next boot. Create that file only on a machine that should be reachable from the
app; never on the laptop.

**Project sessions come back on command, never by themselves.** `lb-spin <name>` or `lb-spin all`
recreates each project's tmux session from `~/.config/lumbergh/active-projects` and types
`claude --continue`. Sessions that exist are skipped, so it is safe to rerun.

**Phone access.** `tailscale serve` config normally survives a reboot. Check with
`tailscale serve status`; if empty: `tailscale serve --bg --https=8444 http://localhost:8420`.

## Staying updated

On a machine that follows ships: `local/lb-update` (see [Ships and updates](ships-and-updates.md)).
It moves forward only, rebuilds, reinstalls `lb-hook` and restarts what it can identify. Then hard
reload the page.

On the desktop, taking upstream changes means `git fetch origin` and replaying the branch on
`origin/main`. A rebase rewrites the branch: a follower cannot fast-forward over that and
`lb-update` refuses ("diverged", or no signed ship ahead). After such a rebase, check the new
ship by hand on the follower and reset to it.

## Known laptop trap (WSL)

After a reboot WSL has no network (Claude says ConnectionRefused, the page "loads" from the PWA
cache but reloads reach no server, and `wslinfo --networking-mode` says `none`). That is the
recurring mirrored-networking failure (0x8007054f). From an admin PowerShell:

```powershell
wsl --shutdown; Restart-Service hns -Force; wsl
```
