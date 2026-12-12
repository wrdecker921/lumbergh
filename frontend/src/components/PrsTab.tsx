import { useCallback, useEffect, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { getApiBase } from '../config'
import ReviewChangesButton, { type ReviewJob } from './ReviewChanges'

/** One open pull request, as the backend's PR inbox (lumbergh.review_prs) lists it. */
export interface PrRow {
  number: number
  title: string
  author: string
  updatedAt: string | null
  draft: boolean
  head: string
  url: string
  /** The PR of the branch this session is on: its own work, reviewed from the Git tab. */
  own: boolean
  /** GitHub's review decision is APPROVED: ready to merge as far as reviews go. */
  approved?: boolean
  /** Where it stands with you, for the first two groups. */
  state?: string
  /** Why it is in its group, in a word or two: team, you approved, ... */
  tag?: string
  /** Your own PR (gh's login): its tests and linters run by default. */
  mine?: boolean
  additions?: number
  deletions?: number
}

export interface PrInbox {
  available: boolean
  waiting: PrRow[]
  reviewed: PrRow[]
  other: PrRow[]
  /** Why the list is empty: gh's own words, or "No open pull requests." */
  reason?: string | null
}

const enc = encodeURIComponent

async function getJson(url: string, body?: object): Promise<Record<string, unknown>> {
  try {
    const res = await fetch(url, {
      method: body === undefined ? 'GET' : 'POST',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) return { detail: typeof data.detail === 'string' ? data.detail : `${res.status}` }
    return data
  } catch {
    return { detail: 'could not reach Lumbergh (is the server running?)' }
  }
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

async function fetchInbox(session: string, refresh = false): Promise<PrInbox> {
  const d = (await getJson(
    `${getApiBase()}/sessions/${enc(session)}/prs${refresh ? '?refresh=1' : ''}`
  )) as unknown as PrInbox & { detail?: string }
  return d && Array.isArray(d.waiting)
    ? d
    : { available: false, waiting: [], reviewed: [], other: [], reason: d?.detail }
}

async function fetchJob(session: string): Promise<ReviewJob | null> {
  const d = await getJson(`${getApiBase()}/sessions/${enc(session)}/review`)
  return (d.job as ReviewJob | null) ?? null
}

/** One PR: number and title, then author, age, size, why it is here, and Review. */
function PrItem({
  p,
  status,
  busy,
  onReview,
}: {
  p: PrRow
  /** Where this PR's review stands, when it has one. */
  status: string | null
  busy: number | null
  onReview: (p: PrRow) => void
}) {
  const tag = status ?? p.tag ?? (p.approved ? 'approved' : '')
  const size = (p.additions ?? 0) + (p.deletions ?? 0) > 0
  return (
    <li
      className="px-3 py-2 border-b border-border-subtle hover:bg-control-bg"
      data-testid={`pr-row-${p.number}`}
    >
      <div className="flex items-baseline gap-2 min-w-0">
        <a
          href={p.url}
          target="_blank"
          rel="noreferrer"
          className="shrink-0 font-mono text-text-tertiary hover:underline"
          title="Open on GitHub"
        >
          #{p.number}
        </a>
        <span className="flex-1 min-w-0 truncate text-text-primary" title={p.title}>
          {p.title}
        </span>
      </div>
      <div className="mt-1 flex items-center gap-2 text-xs text-text-tertiary">
        <span className="truncate">{p.author}</span>
        <span>{age(p.updatedAt)}</span>
        {size && (
          <span className="tabular-nums">
            <span className="text-success">+{p.additions ?? 0}</span>{' '}
            <span className="text-danger">-{p.deletions ?? 0}</span>
          </span>
        )}
        <span className="ml-auto flex items-center gap-2">
          {tag && (
            <span
              className="px-1.5 py-0.5 rounded border border-border-default text-text-secondary"
              data-testid={`pr-tag-${p.number}`}
            >
              {tag}
            </span>
          )}
          {p.own ? (
            <span>your branch</span>
          ) : (
            <button
              onClick={() => onReview(p)}
              disabled={busy !== null}
              data-testid={`pr-review-${p.number}`}
              className="px-2.5 py-0.5 rounded border border-action bg-action/25 text-text-primary font-medium hover:bg-action/40 disabled:opacity-50"
            >
              {busy === p.number ? 'Starting…' : 'Review'}
            </button>
          )}
        </span>
      </div>
    </li>
  )
}

const visible = (list: PrRow[]) => list.filter((p) => !p.draft)

/** The three groups, drafts hidden (and counted), or a quiet line when there is nothing. */
function PrList({
  inbox,
  prJob,
  busy,
  onReview,
  runChecks,
  setRunChecks,
}: {
  inbox: PrInbox | null
  prJob: ReviewJob | null
  busy: number | null
  onReview: (p: PrRow) => void
  runChecks: boolean
  setRunChecks: (on: boolean) => void
}) {
  if (!inbox) return <p className="px-3 py-3 text-text-tertiary">Loading pull requests…</p>
  const all = [...inbox.waiting, ...(inbox.reviewed ?? []), ...inbox.other]
  if (!inbox.available || visible(all).length === 0)
    return (
      <p className="px-3 py-3 text-text-tertiary" data-testid="prs-empty">
        {inbox.available
          ? (inbox.reason ?? 'No open pull requests.')
          : `Can't list pull requests: ${inbox.reason ?? 'gh gave no answer'}`}
      </p>
    )
  const drafts = all.filter((p) => p.draft).length
  const statusOf = (p: PrRow) =>
    prJob && prJob.pr === p.number ? (JOB_WORDS[prJob.state] ?? null) : null
  const group = (title: string, list: PrRow[], testid: string) =>
    visible(list).length > 0 && (
      <section data-testid={testid}>
        <h3 className="px-3 pt-3 pb-1 text-xs text-text-tertiary">
          {title} · {visible(list).length}
        </h3>
        <ul>
          {visible(list).map((p) => (
            <PrItem key={p.number} p={p} status={statusOf(p)} busy={busy} onReview={onReview} />
          ))}
        </ul>
      </section>
    )
  return (
    <>
      {group('Waiting on you', inbox.waiting, 'prs-waiting')}
      {group('You reviewed, not approved to merge yet', inbox.reviewed ?? [], 'prs-reviewed')}
      {group('Other open', inbox.other, 'prs-other')}
      {drafts > 0 && (
        <p className="px-3 py-2 text-xs text-text-tertiary">
          {drafts} draft{drafts === 1 ? '' : 's'} hidden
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

/** The session's repo's open pull requests, waiting-on-you first. Review starts the same
 * first-pass review as before (a throwaway copy, read-only on GitHub); its result opens
 * from the button at the top, and goes back to this session for its opinion. */
export default function PrsTab({
  sessionName,
  onWaiting,
}: {
  sessionName: string
  /** How many wait on you, for the tab's label. */
  onWaiting?: (n: number) => void
}) {
  const [inbox, setInbox] = useState<PrInbox | null>(null)
  const [job, setJob] = useState<ReviewJob | null>(null)
  const [runChecks, setRunChecks] = useState(false)
  const [busy, setBusy] = useState<number | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [jobKey, setJobKey] = useState(0)

  const apply = useCallback(
    (box: PrInbox) => {
      setInbox(box)
      onWaiting?.(box.available ? box.waiting.length : 0)
    },
    [onWaiting]
  )
  const refreshList = () => void fetchInbox(sessionName, true).then(apply)
  const loadJob = () => fetchJob(sessionName).then(setJob)

  useEffect(() => {
    let gone = false
    void fetchInbox(sessionName).then((box) => !gone && apply(box))
    void fetchJob(sessionName).then((j) => !gone && setJob(j))
    return () => {
      gone = true
    }
  }, [sessionName, apply])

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
  const openNumbers = new Set(
    inbox ? [...inbox.waiting, ...(inbox.reviewed ?? []), ...inbox.other].map((p) => p.number) : []
  )
  const prJob = job && job.pr && openNumbers.has(job.pr) && job.state !== 'dismissed' ? job : null

  return (
    <div className="h-full flex flex-col text-sm" data-testid="prs-tab">
      <div className="flex items-center gap-2 px-3 py-2 border-b border-border-default">
        <span className="font-medium text-text-primary">Pull requests</span>
        {prJob && <ReviewChangesButton key={jobKey} sessionName={sessionName} />}
        <button
          onClick={refreshList}
          className="ml-auto p-1 rounded text-text-tertiary hover:text-text-primary hover:bg-control-bg-hover"
          title="Refresh from GitHub"
          aria-label="Refresh pull requests"
          data-testid="prs-refresh"
        >
          <RefreshCw size={14} />
        </button>
      </div>
      {problem && <p className="px-3 py-2 text-xs text-danger">{problem}</p>}
      <div className="flex-1 min-h-0 overflow-y-auto">
        <PrList
          inbox={inbox}
          prJob={prJob}
          busy={busy}
          onReview={(row) => void review(row)}
          runChecks={runChecks}
          setRunChecks={setRunChecks}
        />
      </div>
    </div>
  )
}
