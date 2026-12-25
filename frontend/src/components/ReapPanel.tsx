import { useCallback, useEffect, useState } from 'react'
import { Lock, X } from 'lucide-react'
import { getApiBase } from '../config'
import { parseSessionsPayload } from '../utils/sessionStatus'
import type { Readiness, Verdict } from '../utils/reapVerdict'
import { reapVerdict } from '../utils/reapVerdict'
import ReviewChangesButton from './ReviewChanges'

interface Row {
  path: string
  repo: string
  branch: string | null
  state: string | null
  session: string | null
  verdict: Verdict
  protection: { reason: string; auto: boolean } | null
}

const enc = encodeURIComponent
const short = (p: string) => p.replace(/^\/home\/[^/]+\//, '~/')

/** Every git worktree behind the live sessions, scanned read-only with the same
 * readiness check `lb worktree reap` uses. Only safe rows can be ticked; a risky row
 * needs its own override checkbox that names what removal would lose, and only then
 * is it removed with force. A branch is deleted along with its folder only when git's
 * safe delete allows it (its work already landed); otherwise it stays. Sessions with no Claude running
 * are listed for information only. */
/** Read-only scan: the worktrees behind the live sessions, with verdicts, plus the
 * sessions that have no Claude running. */
async function scanWorktrees(): Promise<{ rows: Row[]; idle: string[]; note: string }> {
  const res = await fetch(`${getApiBase()}/sessions`)
  const sessions = parseSessionsPayload(await res.json()).filter((s) => s.alive)
  const seen = new Map<
    string,
    { repo: string; branch: string | null; state: string | null; session: string | null }
  >()
  // Every repo Lumbergh knows (sessions live or not, the registry, the repo search
  // directory); an older server without /worktrees/scan gets the per-session view.
  const all = await fetch(`${getApiBase()}/worktrees/scan`)
    .then((r) => (r.ok ? r.json() : null))
    .catch(() => null)
  let note = ''
  if (all) {
    for (const w of all.worktrees ?? [])
      seen.set(w.path, {
        repo: w.repo,
        branch: w.branch ?? null,
        state: w.state ?? null,
        session: w.session ?? null,
      })
    note = `Scanned ${all.repos_scanned} repos${all.capped ? ' (search capped: some folders not looked at)' : ''}.`
  }
  const noAgent: string[] = []
  await Promise.all(
    sessions.map(async (s) => {
      if (!all) {
        const wt = await fetch(`${getApiBase()}/worktrees/for-session/${enc(s.name)}`)
          .then((r) => (r.ok ? r.json() : null))
          .catch(() => null)
        for (const w of wt?.worktrees ?? [])
          seen.set(w.path, {
            repo: w.repo ?? wt.repo,
            branch: w.branch ?? null,
            state: w.state ?? null,
            session: w.session ?? null,
          })
      }
      const ra = await fetch(`${getApiBase()}/sessions/${enc(s.name)}/restart-agent`)
        .then((r) => (r.ok ? r.json() : null))
        .catch(() => null)
      if (ra?.reason === 'no agent is running in this session') noAgent.push(s.name)
    })
  )
  if (!all) note = 'Repos of live sessions only (older server).'
  const scanned = await Promise.all(
    [...seen.entries()].map(async ([path, meta]) => {
      const r: Readiness | null = await fetch(
        `${getApiBase()}/worktrees/readiness?path=${enc(path)}`
      )
        .then((x) => (x.ok ? x.json() : null))
        .catch(() => null)
      const verdict: Verdict = r
        ? reapVerdict(r)
        : { safe: false, losses: ["couldn't check this worktree"], needsForce: true }
      return { path, ...meta, verdict, protection: r?.protected ?? null }
    })
  )
  scanned.sort((a, b) => a.path.localeCompare(b.path))
  return { rows: scanned, idle: noAgent.sort(), note }
}

/** A worktree nothing here can remove: lock, reason, and (when the user set it)
 * the way back. */
function ProtectedRow({
  row,
  busy,
  onUnprotect,
}: {
  row: Row
  busy: boolean
  onUnprotect: () => void
}) {
  return (
    <div
      className="rounded border border-border-default p-2 opacity-80"
      data-testid="reap-row-protected"
    >
      <div className="flex items-start gap-2">
        <Lock size={14} className="mt-0.5 shrink-0 text-text-tertiary" />
        <span className="flex-1 min-w-0">
          <span className="font-mono text-text-primary break-all">{short(row.path)}</span>
          <span className="block text-xs text-text-tertiary">
            Protected: {row.protection?.reason}
          </span>
        </span>
        <ReviewChangesButton folder={row.path} compact />
        {!row.protection?.auto && (
          <button
            onClick={onUnprotect}
            disabled={busy}
            className="shrink-0 text-xs px-2 py-0.5 rounded bg-control-bg hover:bg-control-bg-hover text-text-secondary"
          >
            Unprotect
          </button>
        )}
      </div>
    </div>
  )
}

export default function ReapPanel({ onClose }: { onClose: () => void }) {
  const [rows, setRows] = useState<Row[] | null>(null)
  const [idle, setIdle] = useState<string[]>([])
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [override, setOverride] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<string | null>(null)
  const [note, setNote] = useState('')

  const scan = useCallback(() => {
    scanWorktrees()
      .then(({ rows: found, idle: noAgent, note: scanNote }) => {
        setNote(scanNote)
        setSelected(new Set())
        setOverride(new Set())
        setRows(found)
        setIdle(noAgent)
      })
      .catch(() => setRows([]))
  }, [])

  useEffect(() => {
    scan()
  }, [scan])

  const toggle = (set: Set<string>, path: string) => {
    const next = new Set(set)
    if (next.has(path)) next.delete(path)
    else next.add(path)
    return next
  }

  const setProtected = async (path: string, value: boolean) => {
    await fetch(`${getApiBase()}/worktrees/protect`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, protected: value }),
    }).catch(() => {})
    scan()
  }

  const remove = async () => {
    const chosen = (rows ?? []).filter((r) => selected.has(r.path))
    if (chosen.length === 0) return
    const lines = chosen.map(
      (r) =>
        `  ${short(r.path)}${r.verdict.safe ? '' : `  (loses: ${r.verdict.losses.join('; ')})`}`
    )
    if (
      !confirm(
        `Remove ${chosen.length} worktree folder(s)? A branch whose work already landed is deleted too (git's safe delete); unmerged branches stay.\n\n${lines.join('\n')}`
      )
    )
      return
    setBusy(true)
    const out: string[] = []
    for (const r of chosen) {
      try {
        const res = await fetch(`${getApiBase()}/worktrees/reap`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: r.path, force: r.verdict.needsForce, rm_branch: false }),
        })
        const data = await res.json().catch(() => ({}))
        out.push(
          `${short(r.path)}: ${res.ok ? (data.status ?? 'done') : `failed (${data.detail ?? res.status})`}`
        )
      } catch {
        out.push(`${short(r.path)}: failed (server unreachable)`)
      }
    }
    setBusy(false)
    setResult(out.join('\n'))
    scan()
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="bg-bg-surface border border-border-default rounded-[var(--radius-xl)] w-full max-w-2xl max-h-[85vh] flex flex-col"
        onClick={(e) => e.stopPropagation()}
        data-testid="reap-panel"
      >
        <div className="flex items-center gap-2 px-4 py-3 border-b border-border-default">
          <h2 className="font-semibold text-text-primary">Worktrees: scan &amp; reap</h2>
          <button
            onClick={() => {
              setRows(null)
              scan()
            }}
            className="ml-auto text-xs px-2 py-1 rounded bg-control-bg hover:bg-control-bg-hover text-text-secondary"
          >
            Rescan
          </button>
          <button
            onClick={onClose}
            className="p-1 text-text-tertiary hover:text-text-primary"
            title="Close"
          >
            <X size={16} />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto px-4 py-3 text-sm space-y-2">
          {rows === null && <p className="text-text-tertiary">Scanning…</p>}
          {rows !== null && note && <p className="text-xs text-text-tertiary">{note}</p>}
          {rows?.length === 0 && (
            <p className="text-text-tertiary">No worktrees behind the live sessions.</p>
          )}
          {rows?.map((r) => {
            if (r.protection)
              return (
                <ProtectedRow
                  key={r.path}
                  row={r}
                  busy={busy}
                  onUnprotect={() => setProtected(r.path, false)}
                />
              )
            const allowed = r.verdict.safe || override.has(r.path)
            return (
              <div
                key={r.path}
                className="rounded border border-border-default p-2"
                data-testid="reap-row"
              >
                <label className="flex items-start gap-2">
                  <input
                    type="checkbox"
                    disabled={!allowed || busy}
                    checked={selected.has(r.path)}
                    onChange={() => setSelected((s) => toggle(s, r.path))}
                    aria-label={`Select ${r.path}`}
                  />
                  <span className="flex-1 min-w-0">
                    <span className="font-mono text-text-primary break-all">{short(r.path)}</span>
                    <span className="block text-xs text-text-tertiary">
                      {r.repo} · {r.branch ?? 'detached'}
                      {r.session ? ` · in use by session ${r.session}` : ' · no session'}
                    </span>
                  </span>
                  <span
                    className={`shrink-0 text-xs px-1.5 py-0.5 rounded ${
                      r.verdict.safe ? 'bg-success/20 text-success' : 'bg-danger/20 text-danger'
                    }`}
                  >
                    {r.verdict.safe ? 'safe' : 'at risk'}
                  </span>
                  <ReviewChangesButton folder={r.path} compact />
                  <button
                    onClick={(e) => {
                      e.preventDefault()
                      setProtected(r.path, true)
                    }}
                    disabled={busy}
                    title="Protect: never removable from here"
                    aria-label={`Protect ${r.path}`}
                    className="shrink-0 p-0.5 rounded text-text-tertiary hover:text-text-primary hover:bg-control-bg-hover"
                  >
                    <Lock size={12} />
                  </button>
                </label>
                {!r.verdict.safe && (
                  <label className="mt-1 ml-6 flex items-start gap-2 text-xs text-warning">
                    <input
                      type="checkbox"
                      checked={override.has(r.path)}
                      disabled={busy}
                      onChange={() => {
                        setOverride((s) => toggle(s, r.path))
                        setSelected((s) => {
                          const next = new Set(s)
                          next.delete(r.path)
                          return next
                        })
                      }}
                      aria-label={`Override for ${r.path}`}
                    />
                    <span>Allow removing anyway, accepting: {r.verdict.losses.join('; ')}</span>
                  </label>
                )}
              </div>
            )
          })}
          {idle.length > 0 && (
            <div className="pt-2 text-xs text-text-tertiary">
              Sessions with no Claude running (close them from the dashboard if unneeded):{' '}
              {idle.join(', ')}
            </div>
          )}
          {result && (
            <pre
              className="mt-2 p-2 rounded bg-bg-sunken text-xs whitespace-pre-wrap"
              data-testid="reap-result"
            >
              {result}
            </pre>
          )}
        </div>
        <div className="flex items-center gap-2 px-4 py-3 border-t border-border-default">
          <span className="text-xs text-text-tertiary">
            Read-only until you remove. Landed branches go with their folder; unmerged ones stay.
          </span>
          <button
            onClick={remove}
            disabled={busy || selected.size === 0}
            data-testid="reap-remove"
            className="ml-auto text-xs px-3 py-1.5 rounded bg-danger/80 hover:bg-danger text-white disabled:opacity-40"
          >
            {busy ? 'Removing…' : `Remove selected (${selected.size})`}
          </button>
        </div>
      </div>
    </div>
  )
}
