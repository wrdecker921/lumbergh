import { useCallback, useEffect, useRef, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { getApiBase } from '../config'
import { track } from '../utils/track'
import { enc, getJson } from '../utils/reviewApi'
import { QueueLeftovers, QueueTag, QueueButtons } from './PrQueue'
import { usePrQueue, type PrQueue, type QueueItem } from '../hooks/usePrQueue'
import { ReviewedTag, type Reviewed } from './PrReviewed'

/** What every row of the backend's PR inbox (lumbergh.pr_triage) carries. */
interface RowBase {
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

/** A pull request. */
export interface PrRow extends RowBase {
  kind?: 'pr'
  number: number
}

/** Commits pushed to the watched branch without a merged PR, folded into one row of
 * the Merged section. */
export interface PushRow extends RowBase {
  kind: 'push'
  number: null
  /** What the fold goes by - a ship/* tag, a Linear key, or a short sha. */
  label: string
  /** How many commits the row folds together. */
  commits: number
}

export type InboxRow = PrRow | PushRow

export interface PrGroup {
  key: 'stale' | 'needs' | 'mine' | 'author' | 'approved' | 'merged' | 'other'
  title: string
  rows: InboxRow[]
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

/** A push row's time: within the 12-hour window "today" says nothing, the clock does. */
function clock(iso: string | null): string {
  if (!iso) return ''
  return new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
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

const canReview = (p: InboxRow) => p.kind !== 'push' && !p.own && !p.mergedAt

/** Tick a PR to review it (one or many, through the queue). */
function PrTick({ n, queue }: { n: number; queue: PrQueue }) {
  return (
    <input
      type="checkbox"
      checked={queue.ticked.has(n)}
      onChange={() => queue.toggle(n)}
      className="shrink-0 self-center"
      aria-label={`Tick #${n} to review it`}
      data-testid={`pr-tick-${n}`}
    />
  )
}

/** The end of a row: where its review stands in the queue and what to do with it. */
function PrAction({
  p,
  queued,
  queue,
}: {
  p: PrRow
  queued: QueueItem | undefined
  queue: PrQueue
}) {
  if (queued)
    return (
      <>
        <QueueTag item={queued} />
        <QueueButtons item={queued} queue={queue} />
      </>
    )
  return p.own ? <span>your branch</span> : null
}

/** A row's labels: what needs saying once, and nothing that contradicts the rest. */
function labels(p: PrRow, queued: boolean) {
  // Not while a newer review is under way.
  const reviewed = queued ? undefined : p.reviewed
  // About people's reviews on GitHub: beside Lumbergh's own label it reads as untrue.
  const tags = (p.tags ?? []).filter((t) => !((queued || reviewed) && t === 'no review yet'))
  return { tags, reviewed }
}

/** What kind of row this is, said once, in the Merged section only: a merged pull
 * request, or commits pushed to the watched branch without one. */
function KindChip({ kind }: { kind: 'pr' | 'push' }) {
  const push = kind === 'push'
  return (
    <span
      className={`shrink-0 self-center px-1.5 py-0.5 rounded text-[10px] font-semibold tracking-wide ${
        push ? 'bg-success/20 text-success' : 'bg-action/20 text-action'
      }`}
      data-testid={`kind-${kind}`}
    >
      {push ? 'PUSHED' : 'PR'}
    </span>
  )
}

/** Commits pushed to the watched branch without a merged PR, folded into one row: the
 * label it folds by (a ship tag, a Linear key, or a short sha), the newest headline,
 * the count and the clock time. */
function PushItem({ p }: { p: PushRow }) {
  return (
    <li
      className="px-3 py-2 border-b border-border-subtle hover:bg-control-bg"
      data-testid={`push-row-${p.head}`}
    >
      <div className="flex items-baseline gap-2 min-w-0">
        <KindChip kind="push" />
        <a
          href={p.url}
          target="_blank"
          rel="noreferrer"
          className="shrink-0 font-mono text-text-tertiary hover:underline"
          title="Open on GitHub"
          data-track="pr.open_pushed"
        >
          {p.label}
        </a>
        <span className="flex-1 min-w-0 truncate text-text-primary" title={p.title}>
          {p.title}
        </span>
      </div>
      <div className="mt-1 flex items-center gap-2 text-xs text-text-tertiary">
        {p.commits > 1 && <span>{p.commits} commits</span>}
        <span>{clock(p.mergedAt ?? null)}</span>
      </div>
    </li>
  )
}

/** One PR: tick, CI dot, number and title, then author, age, size, why it is here, and where
 * its review stands. */
function PrItem({
  p,
  queue,
  sessionName,
  merged = false,
}: {
  p: PrRow
  sessionName: string
  queue: PrQueue
  /** In the Merged section every row says its kind: this one is a PR. */
  merged?: boolean
}) {
  const queued = queue.items.get(p.number)
  const { tags, reviewed } = labels(p, queued !== undefined)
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
        {merged && <KindChip kind="pr" />}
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
          <PrAction p={p} queued={queued} queue={queue} />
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
  runChecks,
  setRunChecks,
  queue,
  sessionName,
}: {
  sessionName: string
  inbox: PrInbox | null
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
            {g.rows.map((p) =>
              p.kind === 'push' ? (
                <PushItem key={p.head} p={p} />
              ) : (
                <PrItem
                  key={p.number}
                  p={p}
                  queue={queue}
                  sessionName={sessionName}
                  merged={g.key === 'merged'}
                />
              )
            )}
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
    // Another window, or another worktree of the repo, may have refreshed the list the
    // server keeps for the whole repo: read it again (asks GitHub nothing) and take it when
    // it is newer, so the "updated" label never vouches for a list this tab alone still has.
    const catchUp = () => {
      if (document.hidden) return
      void fetchInbox(session).then((box) => {
        if (gone.current || !box.available || !box.fetched_at) return
        if (Date.parse(box.fetched_at) > Date.parse(at)) apply(box)
      })
    }
    const tick = () => {
      look()
      catchUp()
    }
    look()
    const timer = setInterval(tick, 60_000)
    document.addEventListener('visibilitychange', catchUp)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', catchUp)
    }
  }, [at, refreshList, session, apply])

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

/** The session's repo's pull requests, grouped by what each needs from you (Needs you first).
 * Tick one or more and press Review: each goes through the queue (a throwaway copy,
 * read-only on GitHub, then a second opinion in a session of its own). */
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
  const [runChecks, setRunChecks] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const queue = usePrQueue(sessionName, onOpenSession)

  const apply = useCallback(
    (box: PrInbox) => {
      setInbox(box)
      onWaiting?.(box.available ? box.needs : 0)
    },
    [onWaiting]
  )
  const { refreshing, refreshList, since } = useRefresh(sessionName, inbox, apply, setProblem)

  useEffect(() => track('pr.list'), [])

  useEffect(() => {
    let gone = false
    void fetchInbox(sessionName).then((box) => !gone && apply(box))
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

  const prs = (inbox?.groups ?? [])
    .flatMap((g) => g.rows)
    .filter((p): p is PrRow => p.kind !== 'push')
  // A tick left on a PR the queue has since taken is not counted again.
  const ticked = prs.filter(
    (p) => canReview(p) && queue.ticked.has(p.number) && !queue.items.has(p.number)
  )
  return (
    <div className="h-full flex flex-col text-sm" data-testid="prs-tab">
      <div className="flex items-center gap-2 px-3 py-2 border-b border-border-default">
        <span className="font-medium text-text-primary">Pull requests</span>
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
            title="Review each ticked PR: a first pass, then a second opinion in a session of its own, two PRs at a time"
            data-testid="prs-queue"
            data-track="pr.queue"
            className="px-2.5 py-0.5 rounded border border-action bg-action/25 text-text-primary font-medium hover:bg-action/40 disabled:opacity-50"
          >
            Review {ticked.length}
          </button>
        )}
        <RefreshButton since={since} refreshing={refreshing} onClick={refreshList} />
      </div>
      {(problem ?? queue.problem) && (
        <p className="px-3 py-2 text-xs text-danger">{problem ?? queue.problem}</p>
      )}
      <div className="flex-1 min-h-0 overflow-y-auto">
        {inbox && <QueueLeftovers queue={queue} shown={new Set(prs.map((p) => p.number))} />}
        <PrList
          inbox={inbox}
          runChecks={runChecks}
          setRunChecks={setRunChecks}
          queue={queue}
          sessionName={sessionName}
        />
      </div>
    </div>
  )
}
