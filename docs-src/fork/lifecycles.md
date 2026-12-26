---
sources:
  - backend/lumbergh/review_queue.py
  - backend/lumbergh/review_prs.py
  - backend/lumbergh/review_pr.py
  - backend/lumbergh/pr_triage.py
  - backend/lumbergh/review.py
  - backend/lumbergh/routers/review.py
  - backend/lumbergh/routers/agent.py
  - backend/lumbergh/routers/sessions.py
  - backend/lumbergh/hooks/pr_opinion_guard.py
  - backend/lumbergh/review_templates/pr_opinion.md
  - frontend/src/components/PrsTab.tsx
  - frontend/src/components/PrQueue.tsx
  - frontend/src/hooks/usePrQueue.ts
checked_against: 5f51345
---

# Lifecycles

How things move through Lumbergh, step by step. The PR review flow comes first because it has
the most moving parts. For the buttons and settings, see [Review and the PR queue](review-and-pr-queue.md).

## The PR review flow

You tick one or more PRs in the PRs tab and press **Review N**. Each ticked PR becomes a row in
the queue (`~/.config/lumbergh/reviews/queue.json`). A row goes through two steps with nobody
watching:

1. **First pass.** A fresh, headless reviewer (`claude -p`, read-only tools) reads a throwaway
   copy of the PR and writes a saved review.
2. **Second opinion.** Lumbergh opens a new Claude session for that PR and types one hand-back
   line into it. The session reads the review and the PR, then answers in its terminal.

Your own session is never typed into. Nothing is posted to GitHub.

### Row states

The row's tag in the PRs tab shows these words (`PrQueue.tsx`):

| state | tag | means |
|---|---|---|
| `queued` | queued | waiting for a free place, or for memory (the note says which) |
| `first_pass` | first pass... | the headless reviewer is running |
| `opinion` | second opinion... | the PR's own session has the hand-back and is working |
| `asking` | needs you | the session stopped on a question; open it |
| `ready` | ready for you | the answer is in the session's terminal |
| `failed` | failed | something stopped it; the note says why |

```mermaid
stateDiagram-v2
    [*] --> queued: Review pressed
    queued --> first_pass: a place is free and 1000 MB is available
    first_pass --> opinion: first pass saved
    first_pass --> failed: gh, git or the reviewer failed
    first_pass --> failed: Lumbergh restarted
    opinion --> ready: answer recorded (Stop hook)
    opinion --> ready: idle 30 s, answer not recorded (note says so)
    opinion --> asking: blocked 10 s on a question
    opinion --> failed: 30 min passed, session closed, Claude errored, or hand-back not delivered
    asking --> ready: the answer arrives later
    failed --> ready: the answer arrives later (carried on by hand)
    failed --> queued: Retry
    queued --> [*]: Cancel
    opinion --> [*]: Cancel
    ready --> [*]: Done, or 3 days untouched
    asking --> [*]: Done, or 3 days untouched
    failed --> [*]: Done, or 1 day untouched
```

A row in `first_pass` cannot be taken off: `finish()` refuses until the first pass ends.
The page hides the Done button for it.

The first pass has its own job record in `review.py`. Its states are separate from the row's:

```mermaid
stateDiagram-v2
    [*] --> running: review.start
    running --> ready: review saved
    running --> error: reviewer failed or timed out
    ready --> sent: hand-back typed into the PR session
    sent --> ready: delivery failed
    sent --> answered: capture_response matched the reply
    ready --> dismissed: Done
    sent --> dismissed: Done
```

### Who talks to whom

```mermaid
sequenceDiagram
    autonumber
    actor You
    participant Page as PRs tab
    participant Q as review_queue
    participant GH as GitHub (gh, read-only)
    participant R as Reviewer (claude -p)
    participant S as PR session (tmux)
    participant G as pr_opinion_guard
    participant H as lb-hook

    You->>Page: tick PRs, press Review N
    Page->>Q: POST /api/sessions/{name}/prs/queue
    Q-->>Page: rows (and "Not queued: ..." if the queue is full)
    Q->>GH: gh pr view, fetch pull/N/head, comments and reviews
    Q->>R: review request (diff, PR text, discussion, CI, check results)
    R-->>Q: saved review under reviews/ in the data folder
    Q->>S: new worktree under reviews/.desks, new tmux session, claude --settings queue-guard.json
    Q->>S: type the hand-back line when Claude is ready
    loop every tool call
        S->>G: PreToolUse
        G-->>S: allow, or ask a person in the terminal
    end
    S->>H: Stop (turn ended)
    H->>Q: POST /hook-event with the last reply
    Q->>Q: capture_response: save .response.md, log "answered"
    Page->>Q: GET .../prs/queue every 5 s while a row moves
    Q-->>Page: ready for you
    You->>Page: Open, then Done
    Page->>Q: POST .../prs/queue/{n}/done
    Q->>S: close the session, remove the worktree and the PR copy
```

### Moments

Each row is one moment in the flow. "Can it block" means: can this moment stop the PR from
going on.

| event | who fires it | can it block | what's attached |
|---|---|---|---|
| Review N pressed | you, in the PRs tab (`PrsTab.tsx`) | yes: the queue holds 8 rows across all repos; the rest come back as "Not queued: #N". A PR already queued is left alone. Your own branch's PR and merged PRs have no tick box. | number, title, `run_checks` (always on for your own PRs, else the "Also run tests and linters" box), agent provider. Usage: `pr.queue` |
| A row starts | `_pump()`, after an add, a Retry, a Done, a row ending, and on a timer (30 s while held, else hourly) | yes: at most 2 rows run at once; under 1000 MB of available memory (`/proc/meminfo`) every waiting row says "waiting for memory" | the row moves to `first_pass` |
| Agent check | `_work()` calls `guarded()` before anything is paid for | yes: a launch command that is not Claude Code fails the row | nothing |
| First pass | `review_prs.start_review()` then `review.start(queued=True)` | yes: no open PR, fetch or merge-base failure, reviewer error, 20 minute timeout, $10 budget cap | a `git clone --shared` of the repo at the PR head under `~/.config/lumbergh/pr-checkouts/`, with the checkout's environment borrowed; PR body, comments, reviews, threads, CI rollup. Usage: `review.first.start`, `review.first.end` |
| Desk and session made | `_make_desk()`, `_open_session()` | yes: "could not open a session" | a git worktree at your checkout's HEAD, on no branch, under `reviews/.desks/`; your `.claude/settings.local.json` and `CLAUDE.local.md` copied in; a session record of type `pr_review`, named `<repo>-pr<N>`; Claude started with `--settings queue-guard.json` |
| Hand-back typed | `_deliver()` (waits up to 120 s for Claude to be ready) | yes: Claude asks to trust the folder, or never becomes ready | the `pr_opinion.md` line with the review path, review id, PR number and PR folder. Usage: `review.second.start` (`queued`), `session.sent` (`script`) |
| Each tool call | Claude Code's PreToolUse hook runs `pr_opinion_guard.py` | yes: anything that could reach GitHub or send elsewhere waits for a person's yes in the terminal; a guard that cannot run blocks the call | the tool call. Also the `ask` rules in `ASK_FIRST` as a fallback |
| Turn ends | `lb-hook` on Stop, to `POST /api/agent/sessions/{name}/hook-event` | no, it only records | the last reply. It counts as the answer only if it contains "Answer to review `<id>`" and either `R1: confirmed/wrong/unsure` lines or a PR verdict line. Saved as `<review>.response.md`, logged as `answered` in `reviews/log.jsonl`, PR copy deleted. Usage: `review.second.end` |
| Watch | `_watch()`, every 3 s | ends the step: answered gives `ready`; blocked 10 s gives `asking`; idle 30 s with no answer gives `ready` with a note; error 10 s or a closed session gives `failed` | the session's state from the idle monitor (hooks first, screen guess second) |
| Out of time | `_out_of_time()` after 30 minutes | yes, by design | Escape up to 3 times, 40 s apart, then the Claude process is ended. The session and the first pass stay. Row is `failed` |
| Open | you | no | jumps to the PR's session. Hidden while `opinion` runs. Usage: `pr.queue_open` |
| Retry | you, on a `failed` row | refused for any other state | keeps a finished first pass unless the PR has new commits (`head_now`); always starts the second opinion over. Usage: `pr.queue_retry` |
| Done or Cancel | you | refused during `first_pass` | closes the session (only if it is still the one this row opened), removes the desk and the PR copy, marks the job `dismissed` unless it was answered. The saved review and the log stay. Usage: `pr.queue_done`, `review.closed` |
| Hourly sweep | `_tick()` | no | drops `failed` rows after 1 day and `ready` or `asking` rows after 3 days with no activity (row change, hook activity or tmux activity) |
| Lumbergh starts | `main.py` lifespan calls `review_queue.resume()` | no | a row in `first_pass` becomes `failed` ("Lumbergh restarted during the first pass"); a row in `opinion` whose session is alive in its own desk is watched again, otherwise `failed`; `pr_review` sessions whose row is gone are closed |
| Restart Claude or reboot | `routers/sessions.py` | fork is refused | a `pr_review` session's relaunch keeps the guard (`_relaunch_command`, `recreate_tmux_session`); forking one returns 400 |

### What the guard covers, and what it does not

- The guard (`hooks/pr_opinion_guard.py`) reads the whole command, not only how it begins. It
  asks first for `git push`, git with an address of its own, publishing a package, `/dev/tcp`,
  `curl`, `wget`, `ssh`, `lb`, `lb-send`, `tmux`, `claude`, `gh` beyond reading, and connector
  tools whose names say they write.
- Claude's own local tools (Read, Edit, Bash and so on) pass through to your normal settings.
- It is a guard rail, not a sandbox. A script the session writes and runs can still send.
- A Claude you start by hand in the desk folder has no guard.

### The PRs tab list

The list comes from one `gh api graphql` call per refresh (`pr_triage.QUERY`), cached for an
hour per repo and shared by every worktree of it. Groups, top to bottom (`pr_triage.GROUPS`):
Stale (7d+), Needs you, Yours awaiting review, Waiting on others, Approved not merged, Other open,
Merged (last 12 hours). The tab's count is every row that is your move.

After Done, the row shows the last saved review: when, its verdict, and whether the PR has new
commits since (`review_prs.with_reviews`). Clicking it reads the saved review. None of that asks
GitHub anything.

## Other review flows

The Review changes button, folder reviews and review loops use the same `review.py` job, with
one difference: they hold a server-wide lock, so only one runs at a time. The PR queue's
first passes skip that lock and cap themselves (2 at a time). Their hand-back goes into a
session you name. See [Review and the PR queue](review-and-pr-queue.md).

## Other lifecycles

- Gripes: outbox, receiver, ticket, worker, dev, ship. See [Gripes](gripes.md).
- Ships: tag, verify, wait for idle, update, settle. See [Ships and updates](ships-and-updates.md).
