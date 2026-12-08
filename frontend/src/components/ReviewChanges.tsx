import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import MarkdownPreview from '@uiw/react-markdown-preview'
import { ClipboardCheck, Loader2, X } from 'lucide-react'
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
const startReview = (t: Target, req: object) =>
  isFolder(t)
    ? call(`${getApiBase()}/review/folder`, { ...req, path: t.folder })
    : call(base(t.session), req)
const actOn = (t: Target, what: 'send' | 'dismiss', session?: string) =>
  isFolder(t)
    ? call(`${getApiBase()}/review/folder/${what}`, { path: t.folder, session })
    : call(`${base(t.session)}/${what}`, {})

async function call(url: string, body?: object): Promise<{ job?: ReviewJob; detail?: string }> {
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

/** The review of one session: polls while it runs. */
function useReview(target: Target) {
  const [job, setJob] = useState<ReviewJob | null>(null)
  const refresh = useCallback(
    () =>
      call(statusUrl(target))
        .then((d) => setJob(d.job ?? null))
        .catch(() => {}),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [targetLabel(target)]
  )
  useEffect(() => {
    void refresh()
  }, [refresh])
  useEffect(() => {
    if (job?.state !== 'running' && job?.state !== 'sent') return
    const id = setInterval(refresh, 3000)
    return () => clearInterval(id)
  }, [job?.state, refresh])
  return { job, setJob, refresh }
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
  const { job, setJob, refresh } = useReview(target)
  const [asking, setAsking] = useState(false)
  const [open, setOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const start = async (req: StartRequest) => {
    setAsking(false)
    setError(null)
    const d = await startReview(target, req)
    if (d.detail) setError(d.detail)
    else setJob(d.job ?? null)
  }

  const { running, ready, label, title } = look(job)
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
        disabled={running}
        data-testid="review-changes"
        title={title}
        className={`inline-flex items-center gap-1 rounded text-xs ${
          compact ? 'p-1' : 'px-2 py-1'
        } ${
          ready
            ? 'bg-accent/20 text-accent hover:bg-accent/30'
            : 'bg-control-bg hover:bg-control-bg-hover text-text-secondary'
        } disabled:opacity-60`}
      >
        {running ? <Loader2 size={14} className="animate-spin" /> : <ClipboardCheck size={14} />}
        {!compact && label}
      </button>
      {asking && (
        <NoteDialog
          onCancel={() => setAsking(false)}
          onStart={start}
          target={target}
          selected={selected}
        />
      )}
      {error && <ErrorToast text={error} onClose={() => setError(null)} />}
      {open && job && (
        <ReviewPanel
          target={target}
          job={job}
          onClose={() => setOpen(false)}
          onDone={() => {
            setOpen(false)
            void refresh()
          }}
        />
      )}
    </>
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
}

interface Commit {
  sha: string
  short: string
  subject: string
}

/** What the dialog needs: recent commits for "since commit" and whether there was a
 * review before (then "since last review" is the default). */
function useScopeInfo(target: Target) {
  const [info, setInfo] = useState<{
    commits: Commit[]
    lastReviewed: string | null
    checks: string[]
  } | null>(null)
  useEffect(() => {
    fetch(statusUrl(target))
      .then((r) => r.json())
      .then((d) =>
        setInfo({
          commits: d.recentCommits ?? [],
          lastReviewed: d.lastReviewed ?? null,
          checks: d.checks ?? [],
        })
      )
      .catch(() => setInfo({ commits: [], lastReviewed: null, checks: [] }))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targetLabel(target)])
  return info
}

function ScopePicker({
  selected,
  info,
  scope,
  setScope,
  n,
  setN,
  commit,
  setCommit,
}: {
  selected?: ReviewTarget
  info: { commits: Commit[]; lastReviewed: string | null; checks: string[] }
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
      {info.lastReviewed && radio('auto', 'Since the last review')}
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

type Choice = StartRequest['scope'] | 'selected'

function NoteDialog({
  target,
  onCancel,
  onStart,
  selected,
}: {
  target: Target
  onCancel: () => void
  onStart: (req: StartRequest) => void
  selected?: ReviewTarget
}) {
  const info = useScopeInfo(target)
  const [note, setNote] = useState('')
  const [picked, setScope] = useState<Choice | null>(null)
  const [n, setN] = useState(5)
  const [runChecks, setRunChecks] = useState(true)
  const [includeWip, setIncludeWip] = useState(true)
  const [onlyPaths, setOnlyPaths] = useState('')
  const [pickedCommit, setCommit] = useState<string | null>(null)
  const scope: Choice = picked ?? (selected ? 'selected' : info?.lastReviewed ? 'auto' : 'last_n')
  const commit = pickedCommit ?? info?.commits[1]?.sha ?? ''
  const submit = () =>
    onStart({
      note: note.trim() || null,
      run_checks: runChecks,
      uncommitted: includeWip,
      ...(onlyPaths.trim() ? { paths: onlyPaths.trim().split(/[\s,]+/) } : {}),
      scope: scope === 'selected' ? 'since' : scope,
      ...(scope === 'last_n' ? { n } : {}),
      ...(scope === 'since' ? { commit } : {}),
      ...(scope === 'selected' && selected ? { commit: selected.rev } : {}),
    })
  return (
    <Modal onClose={onCancel}>
      <div className="p-4 space-y-3 text-sm" data-testid="review-note-dialog">
        <h2 className="font-semibold text-text-primary">Review changes in {targetLabel(target)}</h2>
        <p className="text-text-tertiary text-xs">
          A fresh Claude (it has not seen this session's conversation) reads the changes and answers
          in a fixed format. It can read files but not change them.
        </p>
        {info ? (
          <ScopePicker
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
          Run the project's tests and linters first (slower; the reviewer gets the results)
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
            disabled={!info}
            data-testid="review-start"
            className="px-3 py-1.5 rounded bg-accent text-white hover:opacity-90 disabled:opacity-50"
          >
            Start review
          </button>
        </div>
      </div>
    </Modal>
  )
}

function ReviewPanel({
  target,
  job,
  onClose,
  onDone,
}: {
  target: Target
  job: ReviewJob
  onClose: () => void
  onDone: () => void
}) {
  const [problem, setProblem] = useState<string | null>(null)
  const [sendTo, setSendTo] = useState('')
  const act = async (what: 'send' | 'dismiss') => {
    const d = await actOn(target, what, what === 'send' ? sendTo : undefined)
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
      <div className="flex justify-end gap-2 px-4 py-3 border-t border-border-default text-sm">
        <button
          onClick={() => act('dismiss')}
          className="px-3 py-1.5 rounded bg-control-bg hover:bg-control-bg-hover"
        >
          Dismiss
        </button>
        {job.state === 'ready' && isFolder(target) && (
          <SessionPicker value={sendTo} onChange={setSendTo} path={job.path} />
        )}
        {job.state === 'ready' && (
          <button
            onClick={() => act('send')}
            disabled={isFolder(target) && !sendTo}
            data-testid="review-send"
            title="Types one line into the session (only when it is idle) pointing at the saved review"
            className="px-3 py-1.5 rounded bg-accent text-white hover:opacity-90 disabled:opacity-50"
          >
            Send to Claude
          </button>
        )}
      </div>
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
          Not reviewed (the change was too big, left out whole): {cut.join(', ')}. Review them
          separately with "Only these paths", e.g. {areas(cut)}.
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
