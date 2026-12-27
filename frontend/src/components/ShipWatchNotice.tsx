import { useEffect, useState } from 'react'
import { getApiBase } from '../config'

/** What the merge watcher did with a PR merged on GitHub (QUA-328, backend ship_watch.py):
 * shipped, held, or refused, once. Nothing where the watcher is off. */
interface WatchState {
  enabled: boolean
  state?: string
  seen?: boolean
  pr?: number
  tag?: string
  reason?: string
  rollback?: string
  subjects?: string[]
}

const SHOWN = new Set(['shipped', 'held', 'refused', 'failed', 'waiting'])
const POLL_MS = 2 * 60 * 1000

function describe(s: WatchState): { title: string; lines: string[]; problem: boolean } {
  const pr = s.pr ? `PR #${s.pr}` : 'A change'
  if (s.state === 'shipped')
    return {
      title: `${pr} merged on GitHub, shipped as ${s.tag ?? 'a new ship'}`,
      lines: (s.subjects ?? []).slice(0, 6),
      problem: false,
    }
  if (s.state === 'waiting')
    return {
      title: `${pr} merged on GitHub is waiting: say "ship" in the chat to finish it`,
      lines: (s.subjects ?? []).slice(0, 6),
      problem: false,
    }
  return {
    title: `${pr} on the fork was not shipped: ${s.reason ?? 'see the log'}`,
    lines: [],
    problem: true,
  }
}

export default function ShipWatchNotice() {
  const [data, setData] = useState<WatchState | null>(null)

  useEffect(() => {
    let cancelled = false
    const load = () =>
      fetch(`${getApiBase()}/ship-watch`)
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => {
          if (!cancelled) setData(d)
        })
        .catch(() => {})
    load()
    const id = setInterval(load, POLL_MS)
    return () => {
      cancelled = true
      clearInterval(id)
    }
  }, [])

  if (!data?.enabled || !data.state || data.seen || !SHOWN.has(data.state)) return null
  const { title, lines, problem } = describe(data)
  const close = () => {
    setData({ ...data, seen: true })
    fetch(`${getApiBase()}/ship-watch/seen`, { method: 'POST' }).catch(() => {})
  }
  const retry = () => {
    setData({ ...data, seen: true })
    fetch(`${getApiBase()}/ship-watch/retry`, { method: 'POST' }).catch(() => {})
  }
  return (
    <div
      data-testid="ship-watch-notice"
      role="status"
      className="fixed bottom-4 left-4 z-50 max-w-md bg-bg-surface border border-border-default rounded-[var(--radius-xl)] shadow-lg px-4 py-3 text-sm"
    >
      <div className={problem ? 'text-danger' : 'text-text-primary'}>{title}</div>
      {lines.length > 0 && (
        <ul className="mt-1 text-xs text-text-secondary list-disc pl-4">
          {lines.map((l) => (
            <li key={l} className="truncate">
              {l}
            </li>
          ))}
        </ul>
      )}
      {data.state === 'shipped' && data.rollback && (
        <div className="mt-2 text-xs text-text-tertiary">
          To go back: rollback branch{' '}
          <code className="select-all text-text-secondary">{data.rollback}</code>
        </div>
      )}
      <div className="mt-2 flex justify-end gap-2">
        {problem && (
          <button
            onClick={retry}
            className="px-3 py-1 text-xs bg-control-bg hover:bg-control-bg-hover rounded"
          >
            Look again
          </button>
        )}
        <button
          onClick={close}
          className="px-3 py-1 text-xs bg-control-bg hover:bg-control-bg-hover rounded"
        >
          OK
        </button>
      </div>
    </div>
  )
}
