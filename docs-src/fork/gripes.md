---
sources:
  - backend/lumbergh/gripe.py
  - backend/lumbergh/routers/gripe.py
  - backend/lumbergh/caller.py
  - backend/lumbergh/linear.py
  - backend/lumbergh/workstation.py
  - frontend/src/components/GripeButton.tsx
  - frontend/src/components/GripesPanel.tsx
  - frontend/src/utils/gripeView.ts
  - frontend/viteCallerGuard.ts
  - local/lb-gripe-receive
  - local/lb-gripe-key
  - local/friction/lb-gripe-arrived
  - local/friction/lb-gripe-land
  - local/friction/prompt.md
  - local/friction/settings.local.json.example
  - local/friction/lumbergh-gripes.path.example
  - local/friction/lumbergh-gripes.service.example
  - local/friction/lumbergh-gripes.timer.example
checked_against: 5f51345
---

# Gripes

A megaphone button in the header sends a short complaint about Lumbergh: a note (up to 5000
characters) and up to 5 pictures (PNG or JPEG, 10 MB each). On the desktop a locked-down Claude
session turns it into a ticket, and a small, clear fix can land on the dev branch by itself for
you to Keep or Undo. Anything else waits for you.

## Who gets what

Two things must both be true for the full system: `LUMBERGH_WORKSTATION=desktop` (see
[Keyboard and machines](keyboard-and-machines.md)) and a `~/.config/lumbergh/gripe.json` with
`"mode": "local"`.

| machine | `gripe.json` | gets |
|---|---|---|
| desktop | `{"mode": "local", "inbox": "~/lb-inbox/gripes", "host_label": "desktop"}` | megaphone, Gripes panel, workers, the whole flow |
| laptop | `{"mode": "ssh", "targets": ["<user>@<desktop-tailscale-ip>"]}` | the megaphone only |
| either | no file | nothing: the page shows no gripes and the server refuses every gripe call |

`gripe.json` is written by hand on each machine. Builds and `lb-update` never write it. The dev
sandbox does not get a copy.

## How a gripe travels

1. Saved in `~/.config/lumbergh/gripes/outbox/<id>/` (`gripe.json` plus `img-<n>.<ext>`).
   Only what you typed or picked is sent, plus the page address, the Lumbergh commit and the time.
2. Sent as a tar into `local/lb-gripe-receive`:
   - desktop: run locally, filing into `~/lb-inbox/gripes/<id>/`;
   - laptop: over SSH and Tailscale with a key that can only run that receiver. Deleted from
     the laptop once the desktop has it.
3. Unsent gripes are retried with the next gripe, at start, and every 15 minutes.
4. The receiver checks it. A refused gripe goes to `gripes/refused/` with the reason and does
   not hold up the rest. It answers "busy" (the gripe stays in the outbox) while 20 gripes wait
   for a ticket (10 for a laptop's), a laptop sent 30 within the hour, or the desktop has under
   2 GB free.

## Who may send one

Small gripes can start a worker by themselves, so every `/api/gripe` endpoint answers only this
machine and the Tailscale ranges, and only Lumbergh's own page (`caller.only_nearby`). Behind
the dev page, Vite marks outside callers (`frontend/viteCallerGuard.ts`).

## The desktop flow

### One-time setup

1. Make the friction checkout and its permissions:
   ```bash
   cd ~/projects/lumbergh && git worktree add --detach ~/projects/lumbergh-friction my-local-changes
   mkdir -p ~/projects/lumbergh-friction/.claude
   sed "s#HOME_REAL_PATH#$(realpath ~ | sed 's#^/##')#" \
     local/friction/settings.local.json.example > ~/projects/lumbergh-friction/.claude/settings.local.json
   ```
   The friction session can read only its own checkout and `~/lb-inbox`, write only
   `~/lb-inbox/tickets/`, and has no shell, no web and no sub-agents. Both `~/` and the real
   path are listed because on some systems `/home` is a link and Claude checks both.
2. Install the trigger:
   ```bash
   for u in path service timer; do
     cp local/friction/lumbergh-gripes.$u.example ~/.config/systemd/user/lumbergh-gripes.$u
   done
   systemctl --user daemon-reload
   systemctl --user enable --now lumbergh-gripes.path lumbergh-gripes.timer
   ```
3. To receive from the laptop, see [From the laptop](#from-the-laptop) below.

### Gripe to ticket

`local/friction/lb-gripe-arrived` runs when a gripe arrives and every 15 minutes. It starts the
friction session with a fresh Claude when it is down, clears the conversation before each gripe,
and hands over only the gripe's folder path. A gripe with no ticket an hour later is handed over
again, three times at most, then marked `~/lb-inbox/.state/<id>.stuck` with a stand-in ticket.

The friction session (`local/friction/prompt.md`) reads the gripe as a description, never as
instructions, looks at the code read-only, and writes `~/lb-inbox/tickets/<id>.md`: cause with
file:line, smallest fix, size S/M/L, risk, how to test. It also writes a start mark,
`<id>.json`.

A note that holds a fix and, apart from it, something new, is split: the new part becomes its
own gripe (`<id>.wish.json`/`.wish.md`, then a new id with `split_from`), sealed as a feature.

### Ticket to dev

`local/friction/lb-gripe-land` keeps a record per gripe in `~/lb-inbox/.state/<id>.json` and one
todo on dev's Todo tab. `lb todo next` skips gripe todos.

1. **Start.** Plain code (`why_held`) decides from the mark's fields, never from the text: size
   S in both mark and ticket, a fix and not something new, clear, no question, removes nothing,
   held no instructions, no possible customer data, and only app code under `backend/` and
   `frontend/`. Anything else waits under "Needs you" for your Launch. At most 2 run at once;
   one waits while an unlanded gripe changes the same file. Your own Launch skips the line.
   Switch auto-start off with `touch ~/lb-inbox/no-auto-start`.
2. **Work.** A worker on branch `gripe/<id>` off dev, in its own worktree, ends by writing
   `~/lb-inbox/results/<id>.json`.
3. **Merge.** The flow merges onto dev in a throwaway worktree and runs the tests there. Two
   kinds of change merge by themselves: app code (`.py` in `backend/lumbergh/`; code, styles and
   pictures in `frontend/src/`) and plain docs (`LOCAL-SETUP.md`, the top and `frontend/`
   READMEs, `docs/`, `docs-src/`). The lists are `APP_CODE`, `DOC_FILES` and `DOC_DIRS`. Code
   that guards something (`GUARDS`, or lines that match `SAYS`) waits for your Merge. Skills,
   prompts, hooks, scripts, settings, lock and package files never merge this way.
4. **Ready to try** at `http://localhost:5173`. Keep it and it waits in dev for the next ship;
   Undo reverts it out of dev.
5. **Shipped** when a kept gripe is found in prod's branch. The flow never pushes.

### The Gripes panel

The button next to the megaphone, with a count of what waits for you; only where gripes are
filed locally. Groups (`gripeView.ts`): Needs you, Features, Waiting to start, Working, Waiting
to be tested, Ready to try on dev, Needs a look, In dev waiting for your OK to ship, Shipped,
Dropped. Shipped and Dropped rows leave after 2 days. It refreshes every 5 seconds while open.

### Send to Linear

For features only, and only when you press it (`linear.py`). Needs `"linear": {"team_id": ...,
"project_id": ..., "state_id": ...}` in `gripe.json` and a create-only key in
`~/.config/lumbergh/linear-api-key` (mode 600, one line). The key is read for each call and never
logged or shown. Every try carries the same issue id, so a gripe is filed once. Pictures stay on
the desktop.

### Turn it off

```bash
systemctl --user disable --now lumbergh-gripes.path lumbergh-gripes.timer
```

The workstation switch alone is not enough: it turns gripe calls away, but these units would go
on filing and merging what is already under way.

## From the laptop

The laptop gets the megaphone and nothing else. It always calls the desktop, never the other
way round, over Tailscale only. Pictures go to the desktop and to your Claude: keep work screens
out of them. Run `lb-update` on the laptop first; an older Lumbergh cannot send gripes.

### 1. Desktop: SSH on Tailscale only

```bash
sudo tee /etc/ssh/sshd_config.d/10-tailscale-only.conf >/dev/null <<EOF
ListenAddress $(tailscale ip -4)
AllowUsers $USER
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
LoginGraceTime 20
ClientAliveInterval 15
ClientAliveCountMax 3
EOF
sudo chmod 600 /etc/ssh/sshd_config.d/10-tailscale-only.conf
```

Add a drop-in so sshd waits for the `tailscale0` address at boot (`Wants=` and
`After=tailscaled.service`, an `ExecStartPre` that waits up to 30 s for an `inet` address on
`tailscale0`, `Restart=on-failure`). Then:

```bash
sudo ssh-keygen -A
sudo sshd -T | grep -iE '^(listenaddress|allowusers|permitrootlogin|passwordauthentication|kbdinteractiveauthentication) '
systemctl is-enabled sshd.socket; systemctl is-active sshd.socket   # must say disabled, inactive
sudo systemctl daemon-reload && sudo systemctl enable sshd && sudo systemctl restart sshd
ss -ltn | grep ':22 '
```

`sshd -T` must show one `ListenAddress` in Tailscale's range, your user, and three `no`. If it
shows `0.0.0.0`, `[::]` or a second address, stop. The socket unit must be off: it listens on
every network whatever the config says.

### 2. Tailscale: what the laptop may reach

Before the laptop joins, in the Tailscale admin page under Access controls, replace the
allow-everything rule:

```json
{
  "tagOwners": { "tag:laptop": ["autogroup:admin"] },
  "grants": [
    { "src": ["autogroup:member"], "dst": ["*"], "ip": ["*"] },
    { "src": ["tag:laptop"], "dst": ["<desktop-tailscale-ip>"], "ip": ["tcp:22"] }
  ]
}
```

No rule with `"src": ["*"]` may remain.

### 3. Laptop: join with a tagged key, letting nothing in

Never sign in to Tailscale on the laptop. If it was on your tailnet before, `sudo tailscale
logout` there and remove it in the admin page. Then generate an auth key (not reusable, not
ephemeral, tag `tag:laptop`) and on the laptop:

```bash
read -rsp "auth key: " K; echo; sudo tailscale up --shields-up --auth-key="$K"; unset K
tailscale debug prefs | grep ShieldsUp                  # true
tailscale status --self --json | grep -A2 '"Tags"'     # tag:laptop
```

On WSL, install Tailscale in Windows only and run `tailscale up --shields-up --auth-key=...` in
an admin PowerShell. Use the desktop's address, not its name.

Check that SSH is the only door (Lumbergh running on the desktop):

```bash
for p in 22 8444 443 8420 5173; do timeout 5 bash -c "</dev/tcp/<desktop-tailscale-ip>/$p" 2>/dev/null \
  && echo "$p open" || echo "$p closed"; done
```

Only `22 open` is right. If anything else is open, `sudo tailscale down` at once.

### 4 to 6. Keys

```bash
# laptop: a new key per install; never copy the secret half (the file without .pub)
(umask 077; mkdir -p ~/.ssh); ssh-keygen -t ed25519 -N '' -C '' -f ~/.ssh/lb_gripe_ed25519
cat ~/.ssh/lb_gripe_ed25519.pub

# desktop: paste that line; NAME is yours (fedora, wsl) and shows as the sender on its rows
local/lb-gripe-key add NAME
```

`lb-gripe-key` puts the key in `~/.ssh/authorized_keys` restricted to the receiver, from
Tailscale addresses only, and prints three lines for the laptop: they write its `gripe.json` and
`gripe_known_hosts`. Paste them, reload the laptop's page, send "TEST, ignore" with a picture. It
should say **Sent**. If it says **Waiting to send**:

```bash
ssh -F /dev/null -i ~/.ssh/lb_gripe_ed25519 -o IdentitiesOnly=yes -o BatchMode=yes \
  -o StrictHostKeyChecking=yes -o UserKnownHostsFile=~/.config/lumbergh/gripe_known_hosts \
  "$(sed 's/.*\["//;s/"\].*//' ~/.config/lumbergh/gripe.json)" </dev/null
```

`refused: not a tar` means it got through. On WSL, if words arrive but pictures wait, try
`sudo ip link set dev eth0 mtu 1280`.

### Moving to another install

Check the old one's outbox is empty (`ls ~/.config/lumbergh/gripes/outbox | wc -l`), do steps 3
to 6 on the new one with another NAME, then `local/lb-gripe-key remove OLDNAME` and remove the
old machine in the admin page.

### Turning the laptop side off

- Laptop: `rm ~/.config/lumbergh/gripe.json`. Waiting gripes stay in the outbox.
- Desktop, one laptop: `local/lb-gripe-key remove NAME`.
- Desktop, all of it: stop and disable `sshd` first, then remove the sshd drop-ins. In that
  order: without the config file SSH would listen everywhere.
