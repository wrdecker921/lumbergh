import { useEffect, useState } from 'react'
import { getApiBase } from '../config'
import { hardReload } from '../utils/serviceWorker'

/** What the server's automatic update (QUA-325, backend self_update.py) last did, shown
 * once: what changed and how to go back, a ship that needs a package install, or one that
 * was refused or put back. Nothing at all where the update is off. */
interface UpdateState {
  enabled: boolean
  state?: string
  seen?: boolean
  tag?: string
  subjects?: string[]
  packages?: string[]
  reason?: string
  rollback?: string
  log?: string[]
}

const SHOWN = new Set(['updated', 'needs-you', 'failed', 'refused'])
const POLL_MS = 5 * 60 * 1000
const SEEN_TIMEOUT_MS = 3000

function describe(data: UpdateState): { title: string; lines: string[] } {
  const tag = data.tag ?? 'a new ship'
  switch (data.state) {
    case 'updated':
      return { title: `Lumbergh updated to ${tag}`, lines: (data.subjects ?? []).slice(0, 6) }
    case 'needs-you':
      return {
        title: `${tag} changes packages; to take it, run: local/lb-update --with-packages`,
        lines: data.packages ?? [],
      }
    case 'failed':
      return {
        title: `The update to ${tag} failed; Lumbergh stayed on the old version`,
        lines: data.log ?? [],
      }
    default:
      return { title: `A ship was not taken: ${data.reason ?? 'refused'}`, lines: [] }
  }
}

export default function SelfUpdateNotice() {
  const [data, setData] = useState<UpdateState | null>(null)

  useEffect(() => {
    let cancelled = false
    const load = () =>
      fetch(`${getApiBase()}/self-update`)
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

  const close = async () => {
    setData({ ...data, seen: true })
    // Seen first, or the reloaded page shows the notice again; but a server that hangs
    // must not hold up the reload.
    await fetch(`${getApiBase()}/self-update/seen`, {
      method: 'POST',
      signal: AbortSignal.timeout(SEEN_TIMEOUT_MS),
    }).catch(() => {})
    // This tab still runs the old frontend.
    if (data.state === 'updated') await hardReload()
  }
  const { title, lines } = describe(data)

  return (
    <div
      data-testid="self-update-notice"
      role="status"
      className="fixed bottom-4 right-4 z-50 max-w-md bg-bg-surface border border-border-default rounded-[var(--radius-xl)] shadow-lg px-4 py-3 text-sm"
    >
      <div className="text-text-primary">{title}</div>
      {lines.length > 0 && (
        <ul className="mt-1 text-xs text-text-secondary list-disc pl-4">
          {lines.map((l) => (
            <li key={l} className="truncate">
              {l}
            </li>
          ))}
        </ul>
      )}
      {data.state === 'updated' && data.rollback && (
        <div className="mt-2 text-xs text-text-tertiary">
          To go back:{' '}
          <code className="block mt-0.5 break-all select-all text-text-secondary">
            {data.rollback}
          </code>
        </div>
      )}
      <div className="mt-2 text-right">
        <button
          onClick={close}
          className="px-3 py-1 text-xs bg-control-bg hover:bg-control-bg-hover rounded"
        >
          {data.state === 'updated' ? 'Reload' : 'OK'}
        </button>
      </div>
    </div>
  )
}
