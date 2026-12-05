---
name: todos
description: >
  Turn the remaining work from this conversation into this repo's Lumbergh backlog with
  `lb todo add`, so it can later be worked one task at a time by /next (by hand or by a
  babysit). Use when the user says something like "write down what's left as todos",
  "dump the rest into todos", or "/todos". Do NOT use to start working the backlog, to
  plan new features from scratch, or outside a Lumbergh-supervised session.
---

# todos — write what's left as Lumbergh todos

The user works by iterating, not by writing lists. At the end of a stretch they ask you
to capture what's left so a fresh session (via `/next`, possibly babysat while they're in
meetings) can carry it forward. Your job is the list, not the work.

## 1. Draft first, add nothing yet

Go back over the conversation and the repo (`git status`, recent commits, failing tests,
TODO notes you left) and list the remaining work. Show the draft to the user before
adding anything — it is the one moment they steer.

Each todo must be:

- **Small and self-contained**: one task that fits one fresh context. Split anything
  bigger.
- **Complete for a session with wiped memory**: name the files, the ticket id, the
  decision already made and why ("use the cached client, we ruled out X because Y"). The
  session doing it will not have this conversation.
- **Checkable**: a clear *done when*, e.g. "unit tests pass", "deployed to the dev
  workspace and job `<name>` ran once successfully, result reported".
- **Ordered by dependency**: earlier todos must not depend on later ones.

Never include a todo that pushes to a remote, opens/merges a pull request, approves
anything, or deploys anywhere but a dev target. If finishing the work needs one of those,
stop the todo at "ready for review" and let the user do the rest.

Anything that needs the user's judgment (a product choice, an unclear requirement, a
trade-off) is **not** a todo: list those separately as questions back to the user.

## 2. Add them, in order

After the user OKs (or edits) the draft, add each todo in order:

```bash
lb todo add "<short imperative task>" --description "<context the next session needs> Done when: <check>."
```

`lb todo add` writes to this repo's backlog (the session's folder by default; `--repo
<path>` otherwise) — the same list as the Todo tab in Lumbergh.

## 3. Finish

Print the backlog with `lb todo` so the user can skim it, then list any open questions.
Then stop: do not start working the list, and do not turn on babysitting — that is the
user's call.
