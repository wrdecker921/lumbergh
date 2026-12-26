---
sources:
  - local/ensure_services.sh
  - local/lb-spin
  - local/lb-hook
  - local/dev-backend
  - backend/lumbergh/review.py
  - backend/lumbergh/review_checks.py
  - backend/lumbergh/review_queue.py
  - backend/lumbergh/schedules.py
  - backend/lumbergh/caller.py
  - backend/lumbergh/workstation.py
  - backend/lumbergh/usage.py
  - backend/lumbergh/claude_telemetry.py
  - backend/lumbergh/self_update.py
  - local/lb-ship-verify
  - local/lb-signed-tags
  - local/lb-plugin-sync
  - local/friction/lb-gripe-land
  - frontend/src/hooks/useSessionSwitchKeys.ts
  - frontend/.npmrc
  - .githooks/pre-push
checked_against: 5f51345
---

# Decisions

Why things are the way they are. Newest last. How-tos are on the feature pages; this page only
keeps the reasons.

## 2026-09-05: run from source, not a patched PyPI install

Upstream had built most of the terminal copy feature. The rest of the local changes live as
commits on the fork's `my-local-changes` branch, built from source. Patching each new PyPI
version by hand was dropped.

## 2026-11-14: remote control starts at boot, and only at boot

It is not in the 30 s heal loop. Exiting remote control on purpose is a way to make the box
unreachable from the Claude app, and the supervisor must not undo that. The guard is
`pgrep -fx` on the whole command line, so a message that only quotes the phrase cannot suppress
a start.

## 2026-11-14: remote control is opt-in per machine; the laptop is never reachable

A file (`remote-control-dir`) is the switch, and the laptop never gets one. Remote control is
disabled on the work account, and a work machine should not be reachable from a phone. The same
rule runs through the gripe setup: the laptop always calls the desktop, never the other way
round; it joins Tailscale with a one-time tagged key and `--shields-up`, and is never signed in
to the account.

## 2026-11-14: project sessions respawn on command, never automatically

`lb-spin` brings sessions back when asked. Nothing restarts Claude sessions at boot by itself.

## 2026-12-04: hooks never slow Claude down

`lb-hook` runs `async`, has a 1.5 s timeout, swallows errors and always exits 0. Exit 2 on Stop
would keep Claude going.

## 2026-12-04: the dev servers run on their own tmux server

So they never show in the sidebar or get flagged when restarted. The dev backend itself starts
with `TMUX` unset so it still watches your sessions; with the dev socket it would find none and
recreate one when a page opened it.

## 2026-12-06: the review's shape is data, not code

Prompts, answer format and hand-back lines are files, and reviewers are JSON entries. The design
was expected to change; changing it should not need a release.

## 2026-12-06: extra review checks live in Lumbergh's config, not the repo

A session working in the repo must not be able to add commands for the server to run. Commands
run as argument lists, never through a shell, and the dialog lists them first. `real_home` only
for commands confirmed read-only.

## 2026-12-07: the soak guard is simple on purpose

It sees only what hooked sessions schedule, through hooks. Reading background shells, Monitors
or hand-typed jobs was judged not worth the complexity.

## 2026-12-15: keep `--host 127.0.0.1` on Fedora

Fedora Workstation's firewall allows incoming ports 1025 to 65535, and Lumbergh has no password by
default.

## 2026-12-16: npm install scripts are off

Install scripts are how hijacked npm packages usually get in. Only esbuild (and fsevents on
macOS) has one, and nothing needs it. It does not stop bad code running later, so it sits next to
the 7-day package age rule, not in place of it.

## 2026-12-16: a pinned, sandboxed secret scanner, installed as a copy

The scanner is third-party code, so it runs only as one reviewed build, with no network and only
the repo's git data. The hook is copied into `.git/hooks`, not set with `core.hooksPath`: that
would skip the check on a branch without the file, and run a stranger's version on theirs.

## 2026-12-17: gripe endpoints answer only this machine and Tailscale

A small gripe can start a Claude worker with nobody looking, so it must come from you: not from
another device on the home network, and not from a website open in the browser.

## 2026-12-19: only Lumbergh's own page may call it, with no list to keep

The page's origin must match the address the request went to, so every way of opening Lumbergh
works on every machine. Names are limited to ones no website can hand out (IP, bare name,
names under `ts.net`, `local` or `localhost`), because a website could point a name of its own at this
machine.

## 2026-12-19: the desktop listens on 127.0.0.1 only

The page guard is about websites. Keeping other devices on the home network out takes a
password or fewer addresses; fewer addresses was chosen, with `tailscale serve` for the phone.

## 2026-12-19: `workstation.env`, and "laptop" by default

One file says which machine this is. Anything unclear means laptop, the cautious side, so a new
machine needs no setup to stay without desktop-only features. It is not called `.env` because
Claude's own settings here refuse to read files of that name.

## 2026-12-19: usage counts hold names and numbers only

The counts answer "what do I use, and who waits for whom". They must never hold what anything is
about, so `usage.py` drops anything not on its list, whatever the caller passes.

## 2026-12-19: a PR's second opinion gets its own worktree

Not your checkout: there it would become the conversation your `claude --continue` resumes. Not
the PR's copy either, whose `.claude` settings are someone else's. A worktree and not a clone,
because Claude trusts a worktree as it does the repo.

## 2026-12-19: two PRs at a time, eight in the queue

Each open session is about 300 MB of memory.

## 2026-12-21: the queue is the only way to review a PR

The per-row Review button and sending a PR review into your own session were removed, so every
PR review ends the same way.

## 2026-12-22: a fix and a wish in one gripe are split

The fix can go on by the normal rules; the new part waits as a feature. Tangled ones stay one
ticket, a feature.

## 2026-12-24: Claude telemetry is an allowlist

Only listed fields are written. A field Claude Code adds later stays out until someone adds it,
so a content switch turned on by mistake (above all on the work laptop) does not leak prompts or
paths.

## 2026-12-24: Ctrl+[ and Ctrl+] no longer switch sessions

In a terminal Ctrl+[ is Escape, which Claude needs. Alt keys took over.

## 2026-12-25: signed ship tags, with a key that exists only on the desktop

A ship is an annotated tag on the commit prod runs, signed after the ship. Three reasons for a tag
rather than signed commits: the reviewed commits are shipped as they are, never re-made at ship
time to add a signature; the tag says "this commit shipped", which a commit signature does not;
and GitHub's "require signed commits" rule would lock out sessions that push from elsewhere
without the desktop's key. The trusted public key sits outside the checkout, so whoever controls
the repo cannot swap it. Only SSH signatures count; a PGP or X.509 one would be checked
against any key in a keyring.

## 2026-12-25: followers move forward only

A signed ship older than what runs is refused, so an old signed tag can never roll a machine
back.

## 2026-12-25: the machine that ships never updates itself

It moves forward on your word. Automatic updates are off wherever `ship-signing` exists.

## 2026-12-25: a changed package stops the automatic update

Installing packages is a person's call (the 7-day rule). `--with-packages` exists only for a
person at the keyboard.

## 2026-12-25: plugin releases are signed, with a separate key

Claude Code cannot check signatures itself, so the laptop's Claude installs only from a copy
Lumbergh has checked. The plugin key is separate from the ship key, and signing is by hand, never
from a hook or a timer, so whoever can push to the plugin repo cannot get a commit signed for
free.
