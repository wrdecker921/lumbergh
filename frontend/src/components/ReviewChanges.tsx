import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import MarkdownPreview from '@uiw/react-markdown-preview'
import { ClipboardCheck, Loader2, Plus, X } from 'lucide-react'
import { getApiBase } from '../config'

export interface ReviewJob {
  state: 'running' | 'ready' | 'error' | 'sent' | 'answered' | 'dismissed'
  reviewer: string
  path: string | null
  review: string | null
  error: string | null
  cost_usd: number | null
  duration_s: number | null
  files: string[]
  checks?: { check: string; result: string }[]
  cut_files?: string[]
  paths?: string[]
  left_behind?: string[]
  answers?: { id: string; verdict: string; evidence: string }[]
  feedback?: string | null
  response_path?: string | null
  /** A worktree review started from a session's row: that session. */
  owner?: string | null
  folder?: string | null
  /** Someone else's pull request: its number and GitHub link. */
  pr?: number | null
  pr_url?: string | null
}

/** A review loop (backend lumbergh.review_loop): review, the session fixes what it
 * confirms, review again, until ship or a limit. */
export interface ReviewLoop {
  session: string
  max_rounds: number
  cost_limit: number
  state: string // running | done | interrupted
  reason: string | null
  cost: number
  rounds: {
    round: number
    verdict: string | null
    cost: number | null
    findings: { id: string }[]
    answers?: { id: string; verdict: string }[]
    path: string | null
  }[]
}

const enc = encodeURIComponent
const base = (name: string) => `${getApiBase()}/sessions/${enc(name)}/review`

/** What is reviewed: a session's folder, or a folder of its own (e.g. a dev worktree). */
export type Target = { session: string } | { folder: string }

const isFolder = (t: Target): t is { folder: string } => 'folder' in t
const targetLabel = (t: Target) =>
  isFolder(t) ? t.folder.replace(/^\/home\/[^/]+\//, '~/') : t.session
const statusUrl = (t: Target) =>
  isFolder(t) ? `${getApiBase()}/review/folder?path=${enc(t.folder)}` : base(t.session)
const startReview = (t: Target, { loop, where: _where, ...req }: StartRequest) => {
  if (loop) {
    const { session, ...limits } = loop
    return isFolder(t)
      ? call(`${getApiBase()}/review/folder/loop`, { ...req, ...limits, session, path: t.folder })
      : call(`${base(t.session)}/loop`, { ...req, ...limits })
  }
  return isFolder(t)
    ? call(`${getApiBase()}/review/folder`, { ...req, path: t.folder })
    : call(base(t.session), req)
}
const stopLoop = (t: Target) =>
  isFolder(t)
    ? call(`${getApiBase()}/review/folder/loop/stop`, { path: t.folder })
    : call(`${base(t.session)}/loop/stop`, {})
const actOn = (t: Target, what: 'send' | 'dismiss', session?: string, fresh?: boolean) =>
  isFolder(t)
    ? call(`${getApiBase()}/review/folder/${what}`, {
        path: t.folder,
        session,
        ...(fresh ? { fresh: true } : {}),
      })
    : call(`${base(t.session)}/${what}`, {})

// "Start fresh" for a pull request send: the last choice, remembered in this browser.
const FRESH_KEY = 'lumbergh.review.prStartFresh'
function readFresh(): boolean {
  try {
    return localStorage.getItem(FRESH_KEY) === '1'
  } catch {
    return false
  }
}
function writeFresh(on: boolean) {
  try {
    localStorage.setItem(FRESH_KEY, on ? '1' : '0')
  } catch {
    // storage unavailable: the box still works for this send
  }
}

async function call(
  url: string,
  body?: object
): Promise<{
  job?: ReviewJob
  loop?: ReviewLoop | null
  folder?: string | null
  worktrees?: Worktree[]
  prMoved?: { reviewed: string; now: string } | null
  detail?: string
}> {
  let res: Response
  try {
    res = await fetch(url, {
      method: body === undefined ? 'GET' : 'POST',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    return { detail: 'could not reach Lumbergh (is the server running?)' }
  }
  const data = await res.json().catch(() => ({}))
  if (!res.ok) return { detail: typeof data.detail === 'string' ? data.detail : `${res.status}` }
  return data
}

/** Another worktree of a session's repo, with no session of its own. */
export interface Worktree {
  path: string
  branch: string | null
}

/** The review of one session: polls while it runs. */
function useReview(target: Target) {
  const [job, setJob] = useState<ReviewJob | null>(null)
  const [loop, setLoop] = useState<ReviewLoop | null>(null)
  // A session's row can be showing a review of one of its worktrees (folder).
  const [folder, setFolder] = useState<string | null>(null)
  const [worktrees, setWorktrees] = useState<Worktree[]>([])
  const [prMoved, setPrMoved] = useState<{ reviewed: string; now: string } | null>(null)
  const refresh = useCallback(
    () =>
      call(statusUrl(target))
        .then((d) => {
          setJob(d.job ?? null)
          setLoop(d.loop ?? null)
          setFolder(d.folder ?? null)
          setWorktrees(d.worktrees ?? [])
          setPrMoved(d.prMoved ?? null)
        })
        .catch(() => {}),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [targetLabel(target)]
  )
  useEffect(() => {
    void refresh()
  }, [refresh])
  const looping = loop?.state === 'running'
  useEffect(() => {
    if (job?.state !== 'running' && job?.state !== 'sent' && !looping) return
    const id = setInterval(refresh, 3000)
    return () => clearInterval(id)
  }, [job?.state, looping, refresh])
  return { job, loop, folder, worktrees, prMoved, refresh }
}

function loopLook(loop: ReviewLoop) {
  return {
    running: true,
    ready: true,
    label: `Loop: round ${Math.max(1, loop.rounds.length)} of ${loop.max_rounds}…`,
    title: 'A review loop is running: open it to see the rounds or stop it',
  }
}

/** Start what the dialog asked for. A worktree picked on a session's row is reviewed as
 * that folder, owned by the session, which also does any fixing. */
function startFrom(target: Target, req: StartRequest) {
  if (!req.where || isFolder(target)) return startReview(target, req)
  const session = target.session
  return startReview(
    { folder: req.where },
    { ...req, owner: session, loop: req.loop && { ...req.loop, session } }
  )
}

function look(job: ReviewJob | null) {
  const running = job?.state === 'running'
  const ready = job?.state === 'ready' || job?.state === 'error'
  if (running)
    return { running, ready, label: 'Reviewing…', title: 'A fresh reviewer is reading the changes' }
  if (job?.state === 'answered')
    return {
      running,
      ready: true,
      label: 'Review answered',
      title: "Open the review and the session's answer",
    }
  if (ready) return { running, ready, label: 'Review ready', title: 'Open the review' }
  return {
    running,
    ready,
    label: 'Review changes',
    title: 'Have a fresh reviewer check what this session changed',
  }
}

/** "Review changes": a fresh reviewer looks at what this session changed; the result
 * opens in a panel to send back to the session's Claude or dismiss. */
export interface ReviewTarget {
  rev: string
  label: string
}

export default function ReviewChangesButton({
  sessionName,
  folder,
  compact = false,
  selected,
}: {
  sessionName?: string
  /** Review this folder instead of a session's (no session of its own). */
  folder?: string
  compact?: boolean
  /** A commit or range open in the Git panel: offered, and preselected, as the scope. */
  selected?: ReviewTarget
}) {
  const target: Target | null = folder ? { folder } : sessionName ? { session: sessionName } : null
  return target ? <ReviewButton target={target} compact={compact} selected={selected} /> : null
}

function ReviewButton({
  target,
  compact,
  selected,
}: {
  target: Target
  compact: boolean
  selected?: ReviewTarget
}) {
  const { job, loop, folder, worktrees, prMoved, refresh } = useReview(target)
  // The review this row shows may be of one of the session's worktrees.
  const active: Target = folder ? { folder } : target
  const [asking, setAsking] = useState(false)
  const [open, setOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const start = async (req: StartRequest) => {
    setAsking(false)
    setError(null)
    const d = await startFrom(target, req)
    if (d.detail) setError(d.detail)
    else void refresh()
  }

  const looping = loop?.state === 'running'
  const { running, ready, label, title } = looping ? loopLook(loop) : look(job)
  const onClick = () => {
    if (ready) setOpen(true)
    else if (!running) setAsking(true)
  }

  return (
    <>
      <button
        onClick={(e) => {
          e.stopPropagation()
          onClick()
        }}
        disabled={running && !looping}
        data-testid="review-changes"
        title={title}
        className={`inline-flex items-center gap-1 rounded text-xs ${
          compact ? 'p-1' : 'px-2 py-1'
        } ${
          ready
            ? 'bg-action/20 text-action hover:bg-action/30'
            : 'bg-control-bg hover:bg-control-bg-hover text-text-secondary'
        } disabled:opacity-60`}
      >
        {running ? <Loader2 size={14} className="animate-spin" /> : <ClipboardCheck size={14} />}
        {!compact && label}
      </button>
      <NewReviewButton show={ready && !running} onClick={() => setAsking(true)} />
      {asking && (
        <NoteDialog
          onCancel={() => setAsking(false)}
          onStart={start}
          target={target}
          selected={selected}
          worktrees={worktrees}
          onPrStarted={(detail) => {
            setAsking(false)
            if (detail) setError(detail)
            else void refresh()
          }}
        />
      )}
      {error && <ErrorToast text={error} onClose={() => setError(null)} />}
      {open && (
        <OpenReview
          target={active}
          job={job}
          loop={loop}
          onClose={() => setOpen(false)}
          refresh={refresh}
          prMoved={prMoved}
          onAnother={() => {
            setOpen(false)
            setAsking(true)
          }}
        />
      )}
    </>
  )
}

/** A finished review (ready or answered) never blocks the next: this starts another,
 * which then becomes the row's current one. Only a running review blocks. */
function NewReviewButton({ show, onClick }: { show: boolean; onClick: () => void }) {
  if (!show) return null
  return (
    <button
      onClick={(e) => {
        e.stopPropagation()
        onClick()
      }}
      data-testid="review-new"
      title="Start another review (the finished one stays saved)"
      className="inline-flex items-center rounded p-1 text-xs bg-control-bg hover:bg-control-bg-hover text-text-secondary"
    >
      <Plus size={14} />
    </button>
  )
}

/** What the button opens: a running loop's trail, or the review itself. */
function OpenReview({
  target,
  job,
  loop,
  onClose,
  refresh,
  onAnother,
  prMoved,
}: {
  target: Target
  job: ReviewJob | null
  loop: ReviewLoop | null
  onClose: () => void
  refresh: () => Promise<void>
  onAnother: () => void
  prMoved?: { reviewed: string; now: string } | null
}) {
  if (loop?.state === 'running')
    return (
      <LoopPanel target={target} loop={loop} onClose={onClose} onStopped={() => void refresh()} />
    )
  if (!job) return null
  return (
    <ReviewPanel
      target={target}
      job={job}
      loop={loop}
      onClose={onClose}
      onAnother={onAnother}
      prMoved={prMoved}
      onDone={() => {
        onClose()
        void refresh()
      }}
    />
  )
}

/** Dialogs render on the page body, not where the button sits: inside a row's <label>
 * (the Worktrees panel) a click anywhere in the dialog would tick the row's checkbox. */
function Modal({ children, onClose }: { children: React.ReactNode; onClose: () => void }) {
  return createPortal(
    <div
      className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4"
      onClick={(e) => {
        e.stopPropagation()
        onClose()
      }}
    >
      <div
        className="bg-bg-surface border border-border-default rounded-[var(--radius-xl)] w-full max-w-3xl max-h-[85vh] flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        {children}
      </div>
    </div>,
    document.body
  )
}

interface StartRequest {
  note: string | null
  run_checks: boolean
  uncommitted: boolean
  paths?: string[]
  scope: 'auto' | 'last_n' | 'since'
  n?: number
  commit?: string
  /** Loop until the reviewer says ship, within these limits; a folder names who fixes. */
  loop?: { max_rounds: number; cost_limit: number; session?: string }
  /** From a session's row: review this worktree of its repo instead of its own folder. */
  where?: string
  owner?: string
}

interface Commit {
  sha: string
  short: string
  subject: string
}

/** What the dialog needs: recent commits for "since commit" and whether there was a
 * review before (then "since last review" is the default). */
/** The branch's open pull request (found read-only with gh), if it has one. */
interface PullRequest {
  number: number
  title: string
  url: string
  base: string
  base_sha: string
}

interface ScopeInfo {
  commits: Commit[]
  lastReviewed: string | null
  checks: string[]
  pr: PullRequest | null
}

function useScopeInfo(target: Target) {
  const [info, setInfo] = useState<ScopeInfo | null>(null)
  useEffect(() => {
    fetch(statusUrl(target))
      .then((r) => r.json())
      .then((d) =>
        setInfo({
          commits: d.recentCommits ?? [],
          lastReviewed: d.lastReviewed ?? null,
          checks: d.checks ?? [],
          pr: d.pr ?? null,
        })
      )
      .catch(() => setInfo({ commits: [], lastReviewed: null, checks: [], pr: null }))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targetLabel(target)])
  return info
}

function ScopePicker({
  branchWork,
  selected,
  info,
  scope,
  setScope,
  n,
  setN,
  commit,
  setCommit,
}: {
  /** A worktree: offer (and default to) its branch's own commits. */
  branchWork: boolean
  selected?: ReviewTarget
  info: ScopeInfo
  scope: Choice
  setScope: (s: Choice) => void
  n: number
  setN: (n: number) => void
  commit: string
  setCommit: (c: string) => void
}) {
  const radio = (value: Choice, label: React.ReactNode) => (
    <label className="flex items-center gap-2">
      <input
        type="radio"
        name="review-scope"
        checked={scope === value}
        onChange={() => setScope(value)}
      />
      {label}
    </label>
  )
  return (
    <fieldset className="space-y-1.5 text-text-secondary" data-testid="review-scope">
      {selected && radio('selected', selected.label)}
      {info.pr &&
        radio(
          'pr',
          <span className="min-w-0 truncate" title={info.pr.url}>
            This PR's commits - PR #{info.pr.number}: {info.pr.title}
          </span>
        )}
      {info.lastReviewed && radio('auto', 'Since the last review')}
      {!info.lastReviewed && branchWork && radio('auto', "The branch's own commits")}
      {radio(
        'last_n',
        <span className="flex items-center gap-1">
          Last
          <input
            type="number"
            min={1}
            max={50}
            value={n}
            onChange={(e) => setN(Math.max(1, Math.min(50, Number(e.target.value) || 1)))}
            onFocus={() => setScope('last_n')}
            aria-label="Number of commits"
            className="w-14 px-1 py-0.5 rounded bg-bg-sunken border border-border-default"
          />
          commits
        </span>
      )}
      {info.commits.length > 1 &&
        radio(
          'since',
          <span className="flex items-center gap-1 min-w-0">
            Since commit
            <select
              value={commit}
              onChange={(e) => setCommit(e.target.value)}
              onFocus={() => setScope('since')}
              aria-label="Since commit"
              className="min-w-0 max-w-[24rem] truncate px-1 py-0.5 rounded bg-bg-sunken border border-border-default"
            >
              {info.commits.slice(1).map((c) => (
                <option key={c.sha} value={c.sha}>
                  {c.short} {c.subject}
                </option>
              ))}
            </select>
          </span>
        )}
      <p className="text-xs text-text-tertiary">
        Lock files are left out (their package version changes are summarised).
      </p>
    </fieldset>
  )
}

type Choice = StartRequest['scope'] | 'selected' | 'pr'

function defaultScope(
  selected: ReviewTarget | undefined,
  info: ScopeInfo | null,
  worktree: boolean
): Choice {
  if (selected) return 'selected'
  if (info?.pr) return 'pr' // the PR's own commits; its text is the review's goal
  const lastReviewed = info?.lastReviewed
  // "auto": since the last review, else the branch's own work (backend choose_base).
  return lastReviewed || worktree ? 'auto' : 'last_n'
}

function scopeRequest(
  scope: Choice,
  n: number,
  commit: string,
  selected?: ReviewTarget,
  pr?: PullRequest | null
) {
  if (scope === 'selected') return { scope: 'since' as const, commit: selected?.rev }
  if (scope === 'pr') return { scope: 'since' as const, commit: pr?.base_sha }
  if (scope === 'last_n') return { scope, n }
  if (scope === 'since') return { scope, commit }
  return { scope }
}

function NoteDialog({
  target,
  onCancel,
  onStart,
  selected,
  worktrees = [],
  onPrStarted,
}: {
  target: Target
  onCancel: () => void
  onStart: (req: StartRequest) => void
  selected?: ReviewTarget
  worktrees?: Worktree[]
  onPrStarted?: (detail?: string) => void
}) {
  const [where, setWhere] = useState('')
  const info = useScopeInfo(where ? { folder: where } : target)
  const [note, setNote] = useState('')
  const [picked, setScope] = useState<Choice | null>(null)
  const [n, setN] = useState(5)
  const [runChecks, setRunChecks] = useState(true)
  const [includeWip, setIncludeWip] = useState(true)
  const [onlyPaths, setOnlyPaths] = useState('')
  const [pickedCommit, setCommit] = useState<string | null>(null)
  const loopOpts = useLoopOptions(isFolder(target))
  const scope: Choice = picked ?? defaultScope(selected, info, Boolean(where))
  const commit = pickedCommit ?? info?.commits[1]?.sha ?? ''
  const submit = () =>
    onStart({
      note: note.trim() || null,
      run_checks: runChecks,
      uncommitted: includeWip,
      ...(onlyPaths.trim() ? { paths: onlyPaths.trim().split(/[\s,]+/) } : {}),
      ...scopeRequest(scope, n, commit, selected, info?.pr),
      ...loopOpts.request,
      ...(where ? { where } : {}),
    })
  return (
    <Modal onClose={onCancel}>
      <div className="p-4 space-y-3 text-sm" data-testid="review-note-dialog">
        <h2 className="font-semibold text-text-primary">Review changes in {targetLabel(target)}</h2>
        <WherePicker target={target} worktrees={worktrees} where={where} setWhere={setWhere} />
        <PrInboxFor target={target} onStarted={onPrStarted} />
        <p className="text-text-tertiary text-xs">
          A fresh Claude (it has not seen this session's conversation) reads the changes and answers
          in a fixed format. It can read files but not change them.
        </p>
        {info ? (
          <ScopePicker
            branchWork={Boolean(where)}
            selected={selected}
            info={info}
            scope={scope}
            setScope={setScope}
            n={n}
            setN={setN}
            commit={commit}
            setCommit={setCommit}
          />
        ) : (
          <p className="text-xs text-text-tertiary">Loading commits…</p>
        )}
        <label className="flex items-center gap-2 text-text-secondary">
          <input
            type="checkbox"
            checked={includeWip}
            onChange={(e) => setIncludeWip(e.target.checked)}
            data-testid="review-include-wip"
          />
          Include uncommitted changes (marked as possibly unrelated work in progress)
        </label>
        <label className="flex items-center gap-2 text-text-secondary">
          <input
            type="checkbox"
            checked={runChecks}
            onChange={(e) => setRunChecks(e.target.checked)}
            data-testid="review-run-checks"
          />
          Run the project's tests and linters first, for the review started below (slower; the
          reviewer gets the results)
        </label>
        {runChecks && info && (
          <p className="-mt-2 ml-6 text-xs text-text-tertiary" data-testid="review-checks-list">
            {info.checks.length
              ? `Will run: ${info.checks.join(' · ')}`
              : 'No tests or checks found for this repo.'}
          </p>
        )}
        <input
          value={onlyPaths}
          onChange={(e) => setOnlyPaths(e.target.value)}
          placeholder="Only these paths (optional), e.g. frontend/ - for a change too big to review whole"
          aria-label="Only these paths"
          className="w-full px-2 py-1 rounded bg-bg-sunken border border-border-default text-text-primary text-xs"
        />
        <LoopOptions {...loopOpts.props} />
        <textarea
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="Optional: anything the reviewer should focus on"
          className="w-full h-20 p-2 rounded bg-bg-sunken border border-border-default text-text-primary"
        />
        <div className="flex justify-end gap-2">
          <button
            onClick={onCancel}
            className="px-3 py-1.5 rounded bg-control-bg hover:bg-control-bg-hover"
          >
            Cancel
          </button>
          <button
            onClick={submit}
            disabled={!info || loopOpts.needsFixer}
            data-testid="review-start"
            className="px-3 py-1.5 rounded bg-action text-white hover:opacity-90 disabled:opacity-50"
          >
            {loopOpts.props.on ? 'Start loop' : 'Start review'}
          </button>
        </div>
      </div>
    </Modal>
  )
}

function ReviewPanel({
  target,
  job,
  loop,
  onClose,
  onDone,
  onAnother,
  prMoved,
}: {
  target: Target
  job: ReviewJob
  loop?: ReviewLoop | null
  onClose: () => void
  onDone: () => void
  onAnother?: () => void
  prMoved?: { reviewed: string; now: string } | null
}) {
  const [problem, setProblem] = useState<string | null>(null)
  // After a loop the session that was fixing is the natural one to send to.
  const [sendTo, setSendTo] = useState(loop?.session ?? job.owner ?? '')
  // Only a pull request review offers Start fresh; never a loop's or the session's own.
  const canFresh = Boolean(job.pr && job.pr_url && !loop)
  const [fresh, setFreshState] = useState(readFresh)
  const setFresh = (on: boolean) => {
    setFreshState(on)
    writeFresh(on)
  }
  const act = async (what: 'send' | 'dismiss') => {
    const d = await actOn(
      target,
      what,
      what === 'send' ? sendTo : undefined,
      what === 'send' && canFresh && fresh
    )
    if (d.detail) setProblem(d.detail)
    else onDone()
  }
  const meta = [
    job.duration_s != null ? `${Math.round(job.duration_s)}s` : null,
    job.cost_usd != null ? `~$${job.cost_usd.toFixed(2)}` : null,
    `${job.files.length} file${job.files.length === 1 ? '' : 's'}`,
  ]
    .filter(Boolean)
    .join(' · ')
  return (
    <Modal onClose={onClose}>
      <div className="flex items-center gap-2 px-4 py-3 border-b border-border-default">
        <h2 className="font-semibold text-text-primary">Review of {targetLabel(target)}</h2>
        <span className="text-xs text-text-tertiary">{meta}</span>
        <button
          onClick={onClose}
          className="ml-auto p-1 text-text-tertiary hover:text-text-primary"
          title="Close"
        >
          <X size={16} />
        </button>
      </div>
      <div className="flex-1 overflow-y-auto px-4 py-3 text-sm" data-testid="review-panel">
        <LoopSummary loop={loop} />
        <PrMovedNote moved={prMoved} />
        {job.state === 'error' ? (
          <p className="text-danger">The review failed: {job.error}</p>
        ) : (
          <MarkdownPreview
            source={job.review ?? ''}
            style={{ background: 'transparent', fontSize: 14 }}
          />
        )}
        <SessionAnswer job={job} />
        <ReviewFooterNotes job={job} />
        {job.path && <p className="mt-3 text-xs text-text-muted break-all">Saved: {job.path}</p>}
        {problem && <p className="mt-2 text-xs text-danger">{problem}</p>}
      </div>
      <ReviewFooter
        target={target}
        job={job}
        sendTo={sendTo}
        setSendTo={setSendTo}
        act={act}
        onAnother={onAnother}
        fresh={canFresh ? fresh : null}
        setFresh={setFresh}
      />
    </Modal>
  )
}

function ErrorToast({ text, onClose }: { text: string; onClose: () => void }) {
  return (
    <Modal onClose={onClose}>
      <div className="p-4 text-sm space-y-3">
        <p className="text-text-primary">Couldn't start the review: {text}</p>
        <div className="flex justify-end">
          <button
            onClick={onClose}
            className="px-3 py-1.5 rounded bg-control-bg hover:bg-control-bg-hover"
          >
            OK
          </button>
        </div>
      </div>
    </Modal>
  )
}

function ReviewFooterNotes({ job }: { job: ReviewJob }) {
  const checks = job.checks ?? []
  const stray = job.left_behind ?? []
  const cut = job.cut_files ?? []
  return (
    <>
      {cut.length > 0 && (
        <p className="mt-3 text-xs text-warning" data-testid="review-cut">
          Not reviewed (the change was too big, left out whole): {cut.join(', ')}.{' '}
          {job.pr
            ? 'A pull request review takes the whole PR, so ask the session you send this to about them: it can read them in the PR checkout.'
            : `Review them separately with "Only these paths", e.g. ${areas(cut)}.`}
        </p>
      )}
      {checks.length > 0 && (
        <p className="mt-3 text-xs text-text-tertiary">
          Checks run first: {checks.map((c) => `${c.check} ${c.result}`).join(' · ')}
        </p>
      )}
      {stray.length > 0 && (
        <p className="mt-2 text-xs text-danger">
          Changed in the working folder during the review (by the review or by you):{' '}
          {stray.join(', ')}
        </p>
      )}
    </>
  )
}

const VERDICT_STYLE: Record<string, string> = {
  confirmed: 'text-success',
  wrong: 'text-danger',
  unsure: 'text-warning',
}

/** What the reviewed session said about each finding, once it has answered. */
function SessionAnswer({ job }: { job: ReviewJob }) {
  const answers = job.answers ?? []
  if (job.state === 'sent')
    return (
      <p className="mt-3 text-xs text-text-tertiary">
        Sent to Claude; its answer shows here when it finishes.
      </p>
    )
  if (!answers.length) return null
  return (
    <div className="mt-4 border-t border-border-default pt-3 text-xs" data-testid="review-answers">
      <p className="font-semibold text-text-primary mb-1">The session's answer</p>
      <ul className="space-y-1">
        {answers.map((a) => (
          <li key={a.id}>
            <span className="font-mono">{a.id}</span>{' '}
            <span className={VERDICT_STYLE[a.verdict] ?? ''}>{a.verdict}</span>
            {a.evidence && <span className="text-text-tertiary"> - {a.evidence}</span>}
          </li>
        ))}
      </ul>
      {job.feedback && (
        <p className="mt-2 text-text-secondary">Feedback on the review: {job.feedback}</p>
      )}
      {job.response_path && (
        <p className="mt-1 text-text-muted break-all">Full answer: {job.response_path}</p>
      )}
    </div>
  )
}

/** A folder review has no session of its own: pick the one to hand it to (never guessed),
 * or copy the review's path to hand over by hand. */
function SessionPicker({
  value,
  onChange,
  path,
}: {
  value: string
  onChange: (v: string) => void
  path: string | null
}) {
  const [names, setNames] = useState<string[]>([])
  useEffect(() => {
    fetch(`${getApiBase()}/sessions`)
      .then((r) => r.json())
      .then((d) =>
        setNames(
          (d.sessions ?? [])
            .filter((x: { alive?: boolean }) => x.alive)
            .map((x: { name: string }) => x.name)
        )
      )
      .catch(() => setNames([]))
  }, [])
  return (
    <>
      {path && (
        <button
          onClick={() => void navigator.clipboard?.writeText(path)}
          className="px-3 py-1.5 rounded bg-control-bg hover:bg-control-bg-hover"
          title="Copy the review's path"
        >
          Copy path
        </button>
      )}
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-label="Session to send the review to"
        className="px-2 py-1.5 rounded bg-bg-sunken border border-border-default text-text-primary"
      >
        <option value="">Send to which session?</option>
        {names.map((n) => (
          <option key={n} value={n}>
            {n}
          </option>
        ))}
      </select>
    </>
  )
}

/** The top-level folders of the files left out, as a hint for "Only these paths". */
function areas(files: string[]): string {
  const tops = [...new Set(files.map((f) => (f.includes('/') ? f.split('/')[0] + '/' : f)))]
  return tops.slice(0, 4).join(' ')
}

/** The loop choices in the start dialog, and the part of the start request they add. */
function useLoopOptions(folder: boolean) {
  const [on, setOn] = useState(false)
  const [rounds, setRounds] = useState(2)
  const [costLimit, setCostLimit] = useState(2)
  const [fixer, setFixer] = useState('')
  const loop = { max_rounds: rounds, cost_limit: costLimit, ...(folder ? { session: fixer } : {}) }
  return {
    props: { on, setOn, rounds, setRounds, costLimit, setCostLimit, folder, fixer, setFixer },
    request: on ? { loop } : {},
    needsFixer: on && folder && !fixer,
  }
}

/** The loop part of the start dialog: off by default. */
function LoopOptions(p: {
  on: boolean
  setOn: (v: boolean) => void
  rounds: number
  setRounds: (v: number) => void
  costLimit: number
  setCostLimit: (v: number) => void
  folder: boolean
  fixer: string
  setFixer: (v: string) => void
}) {
  const field =
    'w-16 px-1 py-0.5 rounded bg-bg-sunken border border-border-default text-text-primary'
  return (
    <div className="space-y-2">
      <label className="flex items-center gap-2 text-text-secondary">
        <input
          type="checkbox"
          checked={p.on}
          onChange={(e) => p.setOn(e.target.checked)}
          data-testid="review-loop"
        />
        Loop until it says ship (Claude fixes what it confirms, then a fresh review)
      </label>
      {p.on && (
        <div className="ml-6 space-y-1 text-xs text-text-secondary">
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-1">
              Rounds
              <input
                type="number"
                min={1}
                max={5}
                value={p.rounds}
                onChange={(e) => p.setRounds(Number(e.target.value))}
                aria-label="Rounds"
                className={field}
              />
            </label>
            <label className="flex items-center gap-1">
              Cost limit $
              <input
                type="number"
                min={0.1}
                max={20}
                step={0.5}
                value={p.costLimit}
                onChange={(e) => p.setCostLimit(Number(e.target.value))}
                aria-label="Cost limit"
                className={field}
              />
            </label>
            {p.folder && <FixerPicker value={p.fixer} onChange={p.setFixer} />}
          </div>
          <p className="text-text-tertiary">
            The limit counts the reviewer runs only, at the list price Claude reports (plan usage on
            Max, not money charged); Claude's own fixing turns are not counted. Never pushes or
            ships. Stops early on NEEDS FROM BILLY, no new commits, or no answer.
          </p>
        </div>
      )}
    </div>
  )
}

function FixerPicker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [names, setNames] = useState<string[]>([])
  useEffect(() => {
    fetch(`${getApiBase()}/sessions`)
      .then((r) => r.json())
      .then((d) =>
        setNames(
          (d.sessions ?? [])
            .filter((x: { alive?: boolean }) => x.alive)
            .map((x: { name: string }) => x.name)
        )
      )
      .catch(() => setNames([]))
  }, [])
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      aria-label="Session that fixes"
      className="px-1 py-0.5 rounded bg-bg-sunken border border-border-default text-text-primary"
    >
      <option value="">Which session fixes?</option>
      {names.map((n) => (
        <option key={n} value={n}>
          {n}
        </option>
      ))}
    </select>
  )
}

/** Why a finished loop ended, and its rounds, above the last review. */
function LoopSummary({ loop }: { loop?: ReviewLoop | null }) {
  if (!loop?.reason) return null
  return (
    <div
      className="mb-3 rounded border border-border-default p-2 text-xs"
      data-testid="review-loop-summary"
    >
      <p className="text-text-primary">Review loop ended: {loop.reason}</p>
      <LoopTrail loop={loop} />
    </div>
  )
}

function LoopTrail({ loop }: { loop: ReviewLoop }) {
  return (
    <>
      <ol className="mt-1 space-y-0.5 text-text-secondary">
        {loop.rounds.map((r) => {
          const confirmed = (r.answers ?? []).filter((a) => a.verdict === 'confirmed').length
          return (
            <li key={r.round}>
              Round {r.round}: {r.verdict ?? 'no verdict'}, {r.findings.length} finding
              {r.findings.length === 1 ? '' : 's'}
              {r.answers ? `, ${confirmed} confirmed by the session` : ''}
              {r.cost != null ? ` · ~$${r.cost.toFixed(2)}` : ''}
            </li>
          )
        })}
      </ol>
      <p className="mt-1 text-text-tertiary">
        Reviewer cost ~${loop.cost.toFixed(2)} of ${loop.cost_limit.toFixed(2)} · fixes go to{' '}
        {loop.session}
      </p>
    </>
  )
}

/** A running loop: its rounds so far, and Stop. */
function LoopPanel({
  target,
  loop,
  onClose,
  onStopped,
}: {
  target: Target
  loop: ReviewLoop
  onClose: () => void
  onStopped: () => void
}) {
  const [stopping, setStopping] = useState(false)
  return (
    <Modal onClose={onClose}>
      <div className="p-4 space-y-2 text-sm" data-testid="review-loop-panel">
        <h2 className="font-semibold text-text-primary">
          Review loop on {targetLabel(target)}: round {Math.max(1, loop.rounds.length)} of{' '}
          {loop.max_rounds}
        </h2>
        <div className="text-xs">
          <LoopTrail loop={loop} />
        </div>
        <p className="text-xs text-text-tertiary">
          Each review shows in the Review panel when the loop ends. Stop ends it at the next check
          (a review already running finishes first).
        </p>
        <div className="flex justify-end gap-2">
          <button
            onClick={onClose}
            className="px-3 py-1.5 rounded bg-control-bg hover:bg-control-bg-hover"
          >
            Close
          </button>
          <button
            onClick={async () => {
              setStopping(true)
              await stopLoop(target)
              onStopped()
            }}
            disabled={stopping}
            className="px-3 py-1.5 rounded bg-danger text-white hover:opacity-90 disabled:opacity-50"
          >
            {stopping ? 'Stopping…' : 'Stop loop'}
          </button>
        </div>
      </div>
    </Modal>
  )
}

/** On a session's row: review its own folder, or one of its repo's other worktrees that
 * has no session of its own (the session built it there). */
function WherePicker({
  target,
  worktrees,
  where,
  setWhere,
}: {
  target: Target
  worktrees: Worktree[]
  where: string
  setWhere: (v: string) => void
}) {
  if (isFolder(target) || !worktrees.length) return null
  return (
    <label className="flex items-center gap-2 text-text-secondary">
      What
      <select
        value={where}
        onChange={(e) => setWhere(e.target.value)}
        aria-label="What to review"
        className="flex-1 min-w-0 px-2 py-1 rounded bg-bg-sunken border border-border-default text-text-primary"
      >
        <option value="">This session's folder</option>
        {worktrees.map((w) => (
          <option key={w.path} value={w.path}>
            {targetLabel({ folder: w.path }).replace(/^~\/projects\//, '')} (
            {w.branch ?? 'detached'})
          </option>
        ))}
      </select>
    </label>
  )
}

/** Only a session's own dialog has an inbox: a folder has no session to answer. */
function PrInboxFor({
  target,
  onStarted,
}: {
  target: Target
  onStarted?: (detail?: string) => void
}) {
  if (isFolder(target) || !onStarted) return null
  return <PrInbox session={target.session} onStarted={onStarted} />
}

interface PrRow {
  number: number
  title: string
  author: string
  updatedAt: string | null
  draft: boolean
  head: string
  url: string
  /** The PR of the branch this session is on: its own work, reviewed as above. */
  own: boolean
  /** GitHub's review decision is APPROVED: ready to merge as far as reviews go. */
  approved?: boolean
  /** Where it stands with you, for the first two groups. */
  state?: string
  /** Your own PR (gh's login): its tests and linters run by default. */
  mine?: boolean
}

function age(iso: string | null): string {
  if (!iso) return ''
  const days = Math.floor((Date.now() - Date.parse(iso)) / 86_400_000)
  return days < 1 ? 'today' : `${days}d`
}

/** The repo's open pull requests, the ones asking for your review first. Reviewing one
 * uses a throwaway checkout; the result shows on this row and goes back to this session
 * for its opinion. Read-only on GitHub. */
function PrInbox({
  session,
  onStarted,
}: {
  session: string
  onStarted: (detail?: string) => void
}) {
  const [inbox, setInbox] = useState<{
    available: boolean
    waiting: PrRow[]
    reviewed: PrRow[]
    other: PrRow[]
    /** Why the list is empty: gh's own words, or "No open pull requests." */
    reason?: string | null
  } | null>(null)
  const [runChecks, setRunChecks] = useState(false)
  const [busy, setBusy] = useState<number | null>(null)
  useEffect(() => {
    call(`${getApiBase()}/sessions/${enc(session)}/prs`)
      .then((d) => setInbox(d as unknown as typeof inbox))
      .catch(() => setInbox({ available: false, waiting: [], reviewed: [], other: [] }))
  }, [session])
  const review = async (p: PrRow) => {
    setBusy(p.number)
    const d = await call(`${getApiBase()}/sessions/${enc(session)}/prs/${p.number}/review`, {
      run_checks: Boolean(p.mine) || runChecks,
    })
    setBusy(null)
    onStarted(d.detail)
  }
  const rows = (list: PrRow[]) =>
    list.map((p) => (
      <li key={p.number} className="flex items-center gap-2">
        <a
          href={p.url}
          target="_blank"
          rel="noreferrer"
          className="shrink-0 font-mono text-text-tertiary hover:underline"
        >
          #{p.number}
        </a>
        <span className="flex-1 min-w-0 truncate text-text-primary" title={p.title}>
          {p.title}
        </span>
        <span className="shrink-0 text-text-tertiary">
          {[p.author, age(p.updatedAt), p.draft && 'draft', p.approved && 'approved', p.state]
            .filter(Boolean)
            .join(' · ')}
        </span>
        {p.own ? (
          <span className="shrink-0 text-text-tertiary">your branch</span>
        ) : (
          <button
            onClick={() => void review(p)}
            disabled={busy !== null}
            data-testid={`pr-review-${p.number}`}
            className="shrink-0 px-2.5 py-0.5 rounded border border-action bg-action/25 text-text-primary font-medium hover:bg-action/40 disabled:opacity-50"
          >
            {busy === p.number ? 'Starting…' : 'Review'}
          </button>
        )}
      </li>
    ))
  return (
    <details className="text-xs" data-testid="pr-inbox" open>
      <summary className="cursor-pointer text-text-secondary">
        Pull requests
        {inbox?.available && inbox.waiting.length > 0
          ? ` - ${inbox.waiting.length} waiting on you`
          : ''}
      </summary>
      {!inbox ? (
        <p className="mt-1 text-text-tertiary">Loading pull requests…</p>
      ) : !inbox.available ||
        inbox.waiting.length + (inbox.reviewed ?? []).length + inbox.other.length === 0 ? (
        <p className="mt-1 text-text-tertiary" data-testid="pr-inbox-empty">
          {inbox.available
            ? (inbox.reason ?? 'No open pull requests.')
            : `Can't list pull requests: ${inbox.reason ?? 'gh gave no answer'}`}
        </p>
      ) : (
        <div className="mt-1 space-y-2 max-h-56 overflow-y-auto">
          <p className="font-semibold text-text-secondary">
            Waiting on you ({inbox.waiting.length})
          </p>
          <ul className="space-y-1">{rows(inbox.waiting)}</ul>
          {(inbox.reviewed ?? []).length > 0 && (
            <>
              <p className="font-semibold text-text-secondary">
                You reviewed, not approved to merge yet ({inbox.reviewed.length})
              </p>
              <ul className="space-y-1">{rows(inbox.reviewed)}</ul>
            </>
          )}
          <p className="font-semibold text-text-secondary">Other open PRs ({inbox.other.length})</p>
          <ul className="space-y-1">{rows(inbox.other)}</ul>
          <label className="flex items-center gap-2 text-text-tertiary">
            <input
              type="checkbox"
              checked={runChecks}
              onChange={(e) => setRunChecks(e.target.checked)}
            />
            Also run tests and linters for other people's PRs (their unmerged code; your own PRs
            always run them)
          </label>
        </div>
      )}
    </details>
  )
}

/** The result window's buttons: Review another, Dismiss, and Send to Claude. */
function ReviewFooter({
  target,
  job,
  sendTo,
  setSendTo,
  act,
  onAnother,
  fresh,
  setFresh,
}: {
  target: Target
  job: ReviewJob
  sendTo: string
  setSendTo: (v: string) => void
  act: (what: 'send' | 'dismiss') => Promise<void>
  onAnother?: () => void
  /** null: not a pull request, so no Start fresh box. */
  fresh: boolean | null
  setFresh: (on: boolean) => void
}) {
  return (
    <div className="flex justify-end gap-2 px-4 py-3 border-t border-border-default text-sm">
      {onAnother && (
        <button
          onClick={onAnother}
          className="mr-auto px-3 py-1.5 rounded bg-control-bg hover:bg-control-bg-hover"
        >
          Review another
        </button>
      )}
      <button
        onClick={() => act('dismiss')}
        className="px-3 py-1.5 rounded bg-control-bg hover:bg-control-bg-hover"
      >
        Dismiss
      </button>
      {job.state === 'ready' && isFolder(target) && (
        <SessionPicker value={sendTo} onChange={setSendTo} path={job.path} />
      )}
      {job.state === 'ready' && fresh !== null && (
        <label
          className="flex items-center gap-1.5 text-xs text-text-secondary"
          title={`Types /clear (the session's conversation is wiped), then /rename ${job.pr_url ?? ''}, then the review line`}
        >
          <input
            type="checkbox"
            data-testid="review-fresh"
            checked={fresh}
            onChange={(e) => setFresh(e.target.checked)}
          />
          Start fresh: /clear and name it after the PR
        </label>
      )}
      {job.state === 'ready' && (
        <button
          onClick={() => act('send')}
          disabled={isFolder(target) && !sendTo}
          data-testid="review-send"
          title="Types one line into the session (only when it is idle) pointing at the saved review"
          className="px-3 py-1.5 rounded bg-action text-white hover:opacity-90 disabled:opacity-50"
        >
          Send to Claude
        </button>
      )}
    </div>
  )
}

/** A pull request that got new commits after its review: say which commit was read. */
function PrMovedNote({ moved }: { moved?: { reviewed: string; now: string } | null }) {
  if (!moved) return null
  return (
    <p className="mb-3 text-xs text-warning">
      PR has moved on since this review: reviewed {moved.reviewed}, head is now {moved.now}
    </p>
  )
}
