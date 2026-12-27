---
sources:
  - backend/lumbergh/review.py
  - backend/lumbergh/review_queue.py
  - backend/lumbergh/gripe.py
  - backend/lumbergh/hook_state.py
  - backend/lumbergh/schedules.py
  - backend/lumbergh/usage.py
  - backend/lumbergh/claude_telemetry.py
  - backend/lumbergh/editor.py
  - backend/lumbergh/caller.py
  - backend/lumbergh/workstation.py
  - backend/lumbergh/self_update.py
  - backend/lumbergh/plugin_follow.py
  - frontend/src/hooks/useSessionSwitchKeys.ts
  - local/lb-update
  - local/dev-backend
  - local/statusline
  - local/skills/todos/SKILL.md
checked_against: 5f51345
---

# My Lumbergh: what this fork adds

This fork runs on two machines: the desktop, which ships, and the laptop, which follows. Each
line below is one feature and the page that explains it.

## Running it

- **Setup** for the desktop, a Fedora or WSL laptop, and a new machine; reboots; staying
  updated: [Setup](setup.md).
- **Which machine is this**: one line in `workstation.env` says desktop or laptop:
  [Keyboard and machines](keyboard-and-machines.md#which-machine-is-this-desktop-or-laptop).
- **Ships and updates**: signed ship tags, `lb-update`, a laptop that updates itself when idle,
  and signed plugin releases: [Ships and updates](ships-and-updates.md).
- **Dev sandbox**: try a backend change on `:8421` with a copy of prod's data:
  [Dev sandbox](dev-sandbox.md).

## Working with sessions

- **Needs you**: a session is marked "needs you" when Claude is actually waiting on you (a
  question or a permission prompt), told by Claude Code itself rather than guessed from the screen,
  and each session shows the last thing Claude said: [Needs you and status line](needs-you-and-status-line.md).
- **Status line** under each Claude session (model, context, branch, cost, limits):
  [Needs you and status line](needs-you-and-status-line.md#status-line).
- **Soak guard**: restarts skip or ask first when a session has scheduled work:
  [Soak guard](soak-guard.md).
- **Session keys**: Alt+arrows and Alt+digits to switch sessions:
  [Keyboard and machines](keyboard-and-machines.md#session-keys).
- **Pasted pictures**: a screenshot pasted with Ctrl+V lands in the session as its path:
  [Keyboard and machines](keyboard-and-machines.md#pictures-pasted-into-the-terminal).
- **Zed button** in the Files panel: [Zed button](zed-button.md).
- **The todos skill**: turn what's left into a backlog for `/next`:
  [Setup](setup.md#the-todos-skill).

## Reviewing code

- **Review changes**: a fresh, read-only reviewer for what a session changed, with tests first:
  [Review and the PR queue](review-and-pr-queue.md#review-changes).
- **The PR queue**: tick PRs, press Review, get a first pass and a second opinion in a session
  of their own: [Review and the PR queue](review-and-pr-queue.md#the-pr-queue).
- **How the PR flow moves**, with diagrams and a table of every moment:
  [Lifecycles](lifecycles.md).

## Feedback

- **Gripes**: a button in the header for "this is annoying". You type what bugged you, with a
  screenshot if you like; Lumbergh files it as a ticket, and a small fix can be made and merged
  into dev for you to try and keep or drop. The laptop can send gripes too: [Gripes](gripes.md).
- **Usage counts**: names and numbers only, kept on this machine:
  [Usage counts](usage-counts.md).
- **Claude telemetry**: Claude Code's own metrics, without who or what was said:
  [Usage counts](usage-counts.md#claude-telemetry).

## Safety

- Who can reach Lumbergh, only its own page may call it, a secret check before every push, and
  npm install scripts off: [Security](security.md).

## Why

- The reasons behind these choices, dated: [Decisions](decisions.md).
