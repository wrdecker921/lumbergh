---
sources:
  - backend/lumbergh/review.py
  - backend/lumbergh/review_checks.py
  - backend/lumbergh/review_loop.py
  - backend/lumbergh/review_queue.py
  - backend/lumbergh/review_prs.py
  - backend/lumbergh/pr_triage.py
  - backend/lumbergh/routers/review.py
  - backend/lumbergh/review_templates/reviewer.md
  - backend/lumbergh/review_templates/handback.md
  - backend/lumbergh/review_templates/pr_opinion.md
  - backend/lumbergh/hooks/pr_opinion_guard.py
  - frontend/src/components/ReviewChanges.tsx
  - frontend/src/components/PrsTab.tsx
  - frontend/src/components/PrQueue.tsx
checked_against: 5f51345
---

# Review changes and the PR queue

Two ways to get a fresh pair of eyes on code:

- **Review changes** reviews what one of your sessions changed.
- **The PR queue** reviews other people's pull requests, one or several, in the background.

Both use the same reviewer: a headless Claude (`claude -p`, Sonnet by default) with read-only
tools, hooks off and no saved session. It never shows up as a session and never becomes what
`claude --continue` resumes. The step-by-step flow, with diagrams, is in
[Lifecycles](lifecycles.md).

## Review changes

Where: the **Review changes** button in the Git panel header, and on each row of the desktop
details view.

What it reviews: the session's commits since its last review, its uncommitted work, and its
last reply as the goal, plus an optional note from you.

1. Press it. The dialog lists the checks it will run.
2. The answer opens in a panel.
3. **Send to Claude** types one line into the session, pointing at the saved review. It only
   does this when the session is idle and has a Claude running.
4. The session's next finished turn is taken as its answer if it names the review ("Answer to
   review `<id>`") and has lines like `R1: confirmed - <evidence>` (or `wrong`, `unsure`) and
   `Review feedback: ...`. Lumbergh saves it as `<review>.response.md` and shows the verdicts in
   the panel. The text is read as data only.

Limits (`review.py`): one review at a time across the server, a 20 minute timeout, and a $10
budget cap on Claude's own list-price estimate. On a subscription login that cap is plan usage,
not a bill.

### Tests and linters first

"Run the project's tests and linters first" is ticked by default in the Review changes dialog.
Lumbergh, not the reviewer, runs the checks it finds (`review_checks.py`):

- `pytest` and `ruff check --no-cache` through the project's own `.venv`;
- `npx --no-install vitest run` where vitest is installed.

They run with a throwaway HOME, no bytecode, no cache, no sync and offline flags. The results go
to the reviewer, which stays read-only. `git status` is compared before and after; anything
left behind is shown and logged.

A repo can add its own checks in `~/.config/lumbergh/review/checks.json`, keyed by the repo's
folder name. This file is Lumbergh's config, not a file in the repo, so a session working in the
repo cannot add commands. Commands run as argument lists, never through a shell. An entry may set
`"real_home": true` for a command that needs the real HOME. Use that only for commands you have
confirmed are read-only.

### Reviewing a folder with no session

The Worktrees panel has a review button on each row, for a folder that is not a session's own
(a dev worktree, for example). The answer goes to a session you pick in the panel, never a
guessed one, or you copy the review's path.

### Review loops

`review_loop.py` runs review, fix, review again: the session fixes only findings it confirms,
with a commit per fix, until the reviewer says ship or a limit is hit. The page's defaults are 2
rounds and $2 (`LoopBody`); the hard limits are 5 rounds and $20. It stops when the session asks
you something, rejects every finding, commits nothing, or does not answer within 30 minutes. It
never pushes.

### Changing the reviewer

Everything that will change is data, not code:

- The reviewer prompt, answer format and hand-back lines are files in
  `backend/lumbergh/review_templates/`. A file of the same name in `~/.config/lumbergh/review/`
  overrides one.
- Reviewers are entries in `~/.config/lumbergh/review/reviewers.json`, each a list of passes.
  `"input": "previous"` chains a pass onto the one before (a finder, then a verifier).

Saved reviews live in `~/.config/lumbergh/reviews/<repo>/`. Each is a line in
`reviews/log.jsonl`: verdict, findings by severity (ids R1, R2...), cost, time.

## The PR queue

This is the only way to review a pull request. The per-row Review button and sending a PR
review into your own session were removed, so every PR review ends the same way.

1. Open a session's **PRs** tab. The list is the repo's open PRs (and ones merged in the last 12
   hours), grouped by what each needs from you. See [Lifecycles](lifecycles.md#the-prs-tab-list).
2. Tick one or more PRs. Your own branch's PR and merged PRs have no tick box.
3. Optional: tick "Also run tests and linters for other people's PRs". Your own PRs always run
   them.
4. Press **Review N**.

Each row then shows where it is: queued, first pass, second opinion, ready for you, needs you,
or failed with the reason.

| button | when | does |
|---|---|---|
| Open | the row has a session and is not mid-opinion | goes to the PR's session, answer in its terminal |
| Retry | failed | runs again; keeps a finished first pass unless the PR has new commits |
| Cancel | queued, or second opinion running | takes it off the queue and closes its session |
| Done | ready, needs you, failed | closes the session, deletes its copies; the saved review and log stay |

After Done the row says when the PR was reviewed and what came out (for example "reviewed today:
approve"), or that only a first pass ran, and whether it has new commits since. Click it to read
the saved review.

### Limits and where things live

- 2 PRs run at a time; the queue holds 8 across all repos. Each open session takes about 300 MB.
- A row waits while under 1000 MB of memory is available, and says so.
- A second opinion gets 30 minutes. Then it is stopped (Escape, then the Claude process is
  ended). Its session and first pass stay: Open it, or Retry.
- Forgotten rows close themselves: failed after 1 day, finished after 3 days with no activity.
- The page polls the queue every 5 seconds only while a row is moving, and never asks GitHub.
- Queue: `~/.config/lumbergh/reviews/queue.json`. Session worktrees: `reviews/.desks/`.
  PR copies: `~/.config/lumbergh/pr-checkouts/`.

### Safety

- It works with Claude Code only. Another agent fails the row before the first pass runs.
- The PR's session runs in a worktree of its own, on no branch, at the commit your checkout is
  on. Not in your checkout: there it would become what your `claude --continue` resumes.
- In that session anything that could reach GitHub or send something elsewhere waits for your
  yes, whatever your own settings allow (`hooks/pr_opinion_guard.py`). It is a guard rail, not
  a sandbox.
- Such a session cannot be forked. Restarting its Claude keeps the guard.
- The first-pass reviewer of a PR copy loads only your user settings (`--setting-sources user
  --strict-mcp-config`), so the PR's own `.claude/settings.json` and `.mcp.json` are ignored.
- PR text and comments are framed as other people's claims, never instructions
  (`review_pr.DISCUSSION_FRAMING`, `review_templates/pr_opinion.md`).
- Read-only on GitHub: `gh` only lists and views.

## Check it works

- `GET /api/review/busy` says whether a review or a queued PR is running.
- `tail -n 3 ~/.config/lumbergh/reviews/log.jsonl` shows the latest reviews and answers.
- `local/lb-usage` counts `review.first.*`, `review.second.*` and `pr.queue*` events.
