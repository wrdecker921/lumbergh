import { useCallback, useEffect, useRef, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { getApiBase } from '../config'
import { track } from '../utils/track'
import { enc, getJson } from '../utils/reviewApi'
import { QueueLeftovers, QueueTag, QueueButtons } from './PrQueue'
import { usePrQueue, type PrQueue, type QueueItem } from '../hooks/usePrQueue'
import ReviewChangesButton, { type ReviewJob } from './ReviewChanges'
import { ReviewedTag, type Reviewed } from './PrReviewed'

/** One pull request, as the backend's PR inbox (lumbergh.pr_triage) lists it. */
export interface PrRow {
  number: number
  title: string
  author: string
  createdAt: string | null
  updatedAt: string | null
  mergedAt?: string | null
  draft: boolean
  head: string
  url: string
  /** The PR of the branch this session is on: its own work, reviewed from the Git tab. */
  own: boolean
  /** GitHub's review decision is APPROVED: ready to merge as far as reviews go. */
  approved?: boolean
  /** Why it is in its group: 7d+, back to you, mentioned, requested, you approved, merged, you… */
  tags?: string[]
  /** For "back to you": what happened since your review, e.g. "2 new commits, 3/3 threads resolved". */
  detail?: string
  /** Your move (requested, mentioned, back to you): marked the same in Stale and Needs you. */
  move?: boolean
  /** CI on the latest commit: passing, failing, running, or "" (none). */
  ci?: string
  /** Your own PR (gh's login): its tests and linters run by default. */
  mine?: boolean
  additions?: number
  deletions?: number
  /** Lumbergh's last saved review of this PR. */
  reviewed?: Reviewed
}

export interface PrGroup {
  key: 'stale' | 'needs' | 'mine' | 'author' | 'approved' | 'merged' | 'other'
  title: string
  rows: PrRow[]
}

export interface PrInbox {
  available: boolean
  groups: PrGroup[]
  /** How many are your move, in Stale or Needs you: the tab's count. */
  needs: number
  drafts_hidden: number
  /** Why the list is empty: gh's own words, or "No open pull requests." */
  reason?: string | null
  /** When GitHub was asked. */
  fetched_at?: string
}

function age(iso: string | null): string {
  if (!iso) return ''
  const days = Math.floor((Date.now() - Date.parse(iso)) / 86_400_000)
  return days < 1 ? 'today' : `${days}d`
}

const JOB_WORDS: Record<string, string> = {
  running: 'reviewing…',
  ready: 'review ready',
  sent: 'sent to Claude',
  answered: 'answered',
  error: 'review failed',
}

/** `refresh` asks GitHub; else the list there is, however old: the tab shows its age. */
async function fetchInbox(session: string, refresh = false): Promise<PrInbox> {
  const d = (await getJson(
    `${getApiBase()}/sessions/${enc(session)}/prs?${refresh ? 'refresh=1' : 'any_age=1'}`
  )) as unknown as PrInbox & { detail?: string }
  return d && Array.isArray(d.groups)
    ? d
    : { available: false, groups: [], needs: 0, drafts_hidden: 0, reason: d?.detail }
}

async function fetchJob(session: string): Promise<ReviewJob | null> {
  const d = await getJson(`${getApiBase()}/sessions/${enc(session)}/review`)
  return (d.job as ReviewJob | null) ?? null
}

const CI_DOT: Record<string, { cls: string; label: string }> = {
  passing: { cls: 'bg-success', label: 'CI passing' },
  failing: { cls: 'bg-danger', label: 'CI failing' },
  running: { cls: 'bg-warning', label: 'CI running' },
}

/** Author, age (since opened, or since merged), and lines added and removed. */
function PrFacts({ p }: { p: PrRow }) {
  const added = p.additions ?? 0
  const removed = p.deletions ?? 0
  return (
    <>
      <span className="truncate min-w-0">{p.author}</span>
      <span className="shrink-0">{age(p.mergedAt ?? p.createdAt)}</span>
      {added + removed > 0 && (
        <span className="shrink-0 tabular-nums">
          <span className="text-success">+{added}</span>{' '}
          <span className="text-danger">-{removed}</span>
        </span>
      )}
    </>
  )
}

const canReview = (p: PrRow) => !p.own && !p.mergedAt

/** Tick a PR to queue it. */
function PrTick({ n, queue }: { n: number; queue: PrQueue }) {
  return (
    <input
      type="checkbox"
      checked={queue.ticked.has(n)}
      onChange={() => queue.toggle(n)}
      className="shrink-0 self-center"
      aria-label={`Tick #${n} to queue its review`}
      data-testid={`pr-tick-${n}`}
    />
  )
}

/** The end of a row: where its queued review stands and what to do with it, or Review. */
function PrAction({
  p,
  queued,
  busy,
  onReview,
  queue,
}: {
  p: PrRow
  queued: QueueItem | undefined
  busy: number | null
  onReview: (p: PrRow) => void
  queue: PrQueue
}) {
  if (queued)
    return (
      <>
        <QueueTag item={queued} />
        <QueueButtons item={queued} queue={queue} />
      </>
    )
  if (p.own) return <span>your branch</span>
  if (!canReview(p)) return null
  return (
    <button
      onClick={() => onReview(p)}
      disabled={busy !== null}
      data-track="pr.review"
      data-testid={`pr-review-${p.number}`}
      className="px-2.5 py-0.5 rounded border border-action bg-action/25 text-text-primary font-medium hover:bg-action/40 disabled:opacity-50"
    >
      {busy === p.number ? 'Starting…' : 'Review'}
    </button>
  )
}

/** A row's labels: what needs saying once, and nothing that contradicts the rest. */
function labels(p: PrRow, status: string | null, queued: boolean) {
  // Not while a newer review is under way; once answered, its verdict says more than "answered".
  const answered = status === JOB_WORDS.answered && p.reviewed
  const reviewed = !queued && (!status || answered) ? p.reviewed : undefined
  // About people's reviews on GitHub: beside Lumbergh's own label it reads as untrue.
  const known = (p.tags ?? []).filter((t) => !((queued || reviewed) && t === 'no review yet'))
  return { tags: status && !answered ? [status, ...known] : known, reviewed }
}

/** One PR: CI dot, number and title, then author, age, size, why it is here, and Review. */
function PrItem({
  p,
  status,
  busy,
  onReview,
  queue,
  sessionName,
}: {
  p: PrRow
  sessionName: string
  /** Where this PR's review stands, when it has one. */
  status: string | null
  busy: number | null
  onReview: (p: PrRow) => void
  queue: PrQueue
}) {
  const queued = queue.items.get(p.number)
  const { tags, reviewed } = labels(p, status, queued !== undefined)
  const dot = CI_DOT[p.ci ?? '']
  return (
    <li
      className={`px-3 py-2 border-b border-border-subtle hover:bg-control-bg ${
        p.move ? 'border-l-2 border-l-action' : ''
      }`}
      data-testid={`pr-row-${p.number}`}
      data-move={p.move ? 'yes' : undefined}
    >
      <div className="flex items-baseline gap-2 min-w-0">
        {canReview(p) && !queued && <PrTick n={p.number} queue={queue} />}
        {dot && (
          <span
            className={`shrink-0 inline-block w-2 h-2 rounded-full ${dot.cls}`}
            title={dot.label}
            aria-label={dot.label}
            data-testid={`pr-ci-${p.number}`}
          />
        )}
        <a
          href={p.url}
          target="_blank"
          rel="noreferrer"
          className="shrink-0 font-mono text-text-tertiary hover:underline"
          title="Open on GitHub"
          data-track="pr.open_github"
        >
          #{p.number}
        </a>
        <span className="flex-1 min-w-0 truncate text-text-primary" title={p.title}>
          {p.title}
        </span>
      </div>
      <div className="mt-1 flex items-center gap-2 text-xs text-text-tertiary">
        <PrFacts p={p} />
        {/* A label or button never breaks in two: the author's name gives way first, then a
            whole label moves down. 7rem is the age and the line counts. */}
        <span className="ml-auto shrink-0 max-w-[calc(100%-7rem)] flex flex-wrap justify-end items-center gap-1.5 whitespace-nowrap">
          {tags.map((tag) => (
            <span
              key={tag}
              className="px-1.5 py-0.5 rounded border border-border-default text-text-secondary"
              data-testid={`pr-tag-${p.number}`}
            >
              {tag}
            </span>
          ))}
          {reviewed && <ReviewedTag n={p.number} reviewed={reviewed} sessionName={sessionName} />}
          <PrAction p={p} queued={queued} busy={busy} onReview={onReview} queue={queue} />
        </span>
      </div>
      {queued?.note && (
        <p className="mt-1 text-xs text-text-secondary" data-testid={`pr-queue-note-${p.number}`}>
          {queued.note}
        </p>
      )}
      {p.detail && (
        <p className="mt-1 text-xs text-text-secondary" data-testid={`pr-detail-${p.number}`}>
          {p.detail}
        </p>
      )}
    </li>
  )
}

/** The groups (Needs you first), or a quiet line when there is nothing. */
function PrList({
  inbox,
  prJob,
  busy,
  onReview,
  runChecks,
  setRunChecks,
  queue,
  sessionName,
}: {
  sessionName: string
  inbox: PrInbox | null
  prJob: ReviewJob | null
  busy: number | null
  onReview: (p: PrRow) => void
  runChecks: boolean
  setRunChecks: (on: boolean) => void
  queue: PrQueue
}) {
  if (!inbox) return <p className="px-3 py-3 text-text-tertiary">Loading pull requests…</p>
  const shown = inbox.groups.filter((g) => g.rows.length > 0)
  if (!inbox.available || shown.length === 0)
    return (
      <p className="px-3 py-3 text-text-tertiary" data-testid="prs-empty">
        {inbox.available
          ? (inbox.reason ?? 'No open pull requests.')
          : `Can't list pull requests: ${inbox.reason ?? 'gh gave no answer'}`}
      </p>
    )
  const statusOf = (p: PrRow) =>
    prJob && prJob.pr === p.number ? (JOB_WORDS[prJob.state] ?? null) : null
  return (
    <>
      {shown.map((g) => (
        <section
          key={g.key}
          data-testid={`prs-${g.key}`}
          className={g.key === 'needs' ? 'bg-control-bg/40 border-b border-border-default' : ''}
        >
          <h3 className="px-3 pt-5 pb-1.5 text-sm font-semibold text-text-primary">
            {g.title} <span className="font-normal text-text-secondary">· {g.rows.length}</span>
          </h3>
          <ul>
            {g.rows.map((p) => (
              <PrItem
                key={p.number}
                p={p}
                status={statusOf(p)}
                busy={busy}
                onReview={onReview}
                queue={queue}
                sessionName={sessionName}
              />
            ))}
          </ul>
        </section>
      ))}
      {inbox.drafts_hidden > 0 && (
        <p className="px-3 py-2 text-xs text-text-tertiary">
          {inbox.drafts_hidden} draft{inbox.drafts_hidden === 1 ? '' : 's'} hidden
        </p>
      )}
      <label className="flex items-center gap-2 px-3 py-3 text-xs text-text-tertiary">
        <input
          type="checkbox"
          checked={runChecks}
          onChange={(e) => setRunChecks(e.target.checked)}
        />
        Also run tests and linters for other people's PRs (their unmerged code; your own PRs always
        run them)
      </label>
    </>
  )
}

const HOUR = 3_600_000
const AGAIN = 10 * 60_000 // after a refresh by itself that did not work

/** "updated 12m ago", from when GitHub was asked. */
function sinceWords(iso: string | undefined, now: number): string {
  if (!iso) return ''
  const min = Math.max(0, Math.floor((now - Date.parse(iso)) / 60_000))
  if (min < 1) return 'updated just now'
  if (min < 60) return `updated ${min}m ago`
  return min < 1440
    ? `updated ${Math.floor(min / 60)}h ago`
    : `updated ${Math.floor(min / 1440)}d ago`
}

/** Keeps the list fresh without making anyone wait for it: asks GitHub when the button is
 * pressed, and by itself once the list is an hour old and the page is in view. */
function useRefresh(
  session: string,
  inbox: PrInbox | null,
  apply: (box: PrInbox) => void,
  setProblem: (why: string | null) => void
) {
  const [refreshing, setRefreshing] = useState(false)
  const [now, setNow] = useState(() => Date.now())
  const tried = useRef(0)
  const gone = useRef(false)
  useEffect(() => {
    gone.current = false
    return () => {
      gone.current = true
    }
  }, [])
  const at = inbox?.available ? inbox.fetched_at : undefined

  const refreshList = useCallback(async () => {
    tried.current = Date.now()
    setRefreshing(true)
    const box = await fetchInbox(session, true)
    if (gone.current) return // the page shows another session by now, and its count
    setRefreshing(false)
    setNow(Date.now())
    // Offline, say: the list there was is worth more than none.
    if (!box.available && at) setProblem(`Could not refresh: ${box.reason ?? 'gh gave no answer'}`)
    else {
      setProblem(null)
      apply(box)
    }
  }, [session, apply, setProblem, at])

  useEffect(() => {
    if (!at) return
    const look = () => {
      const t = Date.now()
      setNow(t)
      if (!document.hidden && t - Date.parse(at) >= HOUR && t - tried.current >= AGAIN)
        void refreshList()
    }
    look()
    const timer = setInterval(look, 60_000)
    return () => clearInterval(timer)
  }, [at, refreshList])

  return { refreshing, refreshList: () => void refreshList(), since: sinceWords(at, now) }
}

function RefreshButton({
  since,
  refreshing,
  onClick,
}: {
  since: string
  refreshing: boolean
  onClick: () => void
}) {
  return (
    <span className="ml-auto flex items-center gap-1.5 whitespace-nowrap text-xs text-text-tertiary">
      {since && <span data-testid="prs-since">{since}</span>}
      <button
        onClick={onClick}
        disabled={refreshing}
        className="p-1 rounded text-text-tertiary hover:text-text-primary hover:bg-control-bg-hover"
        title="Refresh from GitHub"
        aria-label="Refresh pull requests"
        data-testid="prs-refresh"
      >
        <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
      </button>
    </span>
  )
}

/** The session's repo's pull requests, grouped by what each needs from you (Needs you first). Review starts the same
 * first-pass review as before (a throwaway copy, read-only on GitHub); its result opens
 * from the button at the top, and goes back to this session for its opinion. */
export default function PrsTab({
  sessionName,
  onWaiting,
  onOpenSession,
}: {
  sessionName: string
  /** Open a queued PR's own session, at its terminal. */
  onOpenSession?: (name: string) => void
  /** How many need you, for the tab's label. */
  onWaiting?: (n: number) => void
}) {
  const [inbox, setInbox] = useState<PrInbox | null>(null)
  const [job, setJob] = useState<ReviewJob | null>(null)
  const [runChecks, setRunChecks] = useState(false)
  const [busy, setBusy] = useState<number | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [jobKey, setJobKey] = useState(0)
  const queue = usePrQueue(sessionName, onOpenSession)

  const apply = useCallback(
    (box: PrInbox) => {
      setInbox(box)
      onWaiting?.(box.available ? box.needs : 0)
    },
    [onWaiting]
  )
  const { refreshing, refreshList, since } = useRefresh(sessionName, inbox, apply, setProblem)
  const loadJob = () => fetchJob(sessionName).then(setJob)

  useEffect(() => track('pr.list'), [])

  useEffect(() => {
    let gone = false
    void fetchInbox(sessionName).then((box) => !gone && apply(box))
    void fetchJob(sessionName).then((j) => !gone && setJob(j))
    return () => {
      gone = true
    }
  }, [sessionName, apply])

  // A PR that leaves the queue gets its "reviewed" label: read the list again (kept by the
  // server, so this asks GitHub nothing).
  const queued = queue.items.size
  const before = useRef(0)
  useEffect(() => {
    let gone = false
    if (queued < before.current) void fetchInbox(sessionName).then((box) => !gone && apply(box))
    before.current = queued
    return () => {
      gone = true
    }
  }, [queued, sessionName, apply])

  const review = async (p: PrRow) => {
    setBusy(p.number)
    setProblem(null)
    const d = await getJson(`${getApiBase()}/sessions/${enc(sessionName)}/prs/${p.number}/review`, {
      run_checks: Boolean(p.mine) || runChecks,
    })
    setBusy(null)
    if (typeof d.detail === 'string') setProblem(d.detail)
    await loadJob()
    setJobKey((k) => k + 1) // remount the result button so it picks the new review up
  }

  // The latest PR review, while its PR is still open: its result opens from the top.
  const rows = (inbox?.groups ?? []).flatMap((g) => g.rows)
  const ticked = rows.filter((p) => canReview(p) && queue.ticked.has(p.number))
  const openNumbers = new Set(
    (inbox?.groups ?? [])
      .filter((g) => g.key !== 'merged')
      .flatMap((g) => g.rows.map((p) => p.number))
  )
  const prJob = job && job.pr && openNumbers.has(job.pr) && job.state !== 'dismissed' ? job : null

  return (
    <div className="h-full flex flex-col text-sm" data-testid="prs-tab">
      <div className="flex items-center gap-2 px-3 py-2 border-b border-border-default">
        <span className="font-medium text-text-primary">Pull requests</span>
        {prJob && <ReviewChangesButton key={jobKey} sessionName={sessionName} />}
        {ticked.length > 0 && (
          <button
            onClick={() =>
              void queue.add(
                ticked.map((p) => ({
                  number: p.number,
                  title: p.title,
                  run_checks: Boolean(p.mine) || runChecks,
                }))
              )
            }
            disabled={queue.adding}
            title="Run the first pass and the second opinion for each ticked PR, two PRs at a time"
            data-testid="prs-queue"
            data-track="pr.queue"
            className="px-2.5 py-0.5 rounded border border-action bg-action/25 text-text-primary font-medium hover:bg-action/40 disabled:opacity-50"
          >
            Queue {ticked.length}
          </button>
        )}
        <RefreshButton since={since} refreshing={refreshing} onClick={refreshList} />
      </div>
      {(problem ?? queue.problem) && (
        <p className="px-3 py-2 text-xs text-danger">{problem ?? queue.problem}</p>
      )}
      <div className="flex-1 min-h-0 overflow-y-auto">
        {inbox && <QueueLeftovers queue={queue} shown={new Set(rows.map((p) => p.number))} />}
        <PrList
          inbox={inbox}
          prJob={prJob}
          busy={busy}
          onReview={(row) => void review(row)}
          runChecks={runChecks}
          setRunChecks={setRunChecks}
          queue={queue}
          sessionName={sessionName}
        />
      </div>
    </div>
  )
}
