import { useEffect, useState } from 'react'
import { getApiBase } from '../config'

type Backend = { sandbox: boolean; dataDir: string | null } | null

/** Says which backend this page talks to. In the dev UI (Vite) it is always shown:
 * amber for the sandbox dev backend (local/dev-backend), red for prod -- clicks in
 * the dev UI act on real sessions either way, but only prod's data is real. A
 * production build shows it only if it is somehow served by a sandbox. */
export default function BackendBanner() {
  const [backend, setBackend] = useState<Backend | undefined>(undefined)

  useEffect(() => {
    let cancelled = false
    fetch(`${getApiBase()}/sandbox`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!cancelled) setBackend(data && typeof data.sandbox === 'boolean' ? data : null)
      })
      .catch(() => !cancelled && setBackend(null))
    return () => {
      cancelled = true
    }
  }, [])

  if (backend === undefined) return null
  const sandbox = !!backend?.sandbox
  if (!sandbox && !import.meta.env.DEV) return null

  return (
    <div
      data-testid="backend-banner"
      className={`shrink-0 px-3 py-0.5 text-[11px] text-center font-medium ${
        sandbox ? 'bg-warning/20 text-warning' : 'bg-danger/20 text-danger'
      }`}
      title={sandbox && backend?.dataDir ? `Data copy: ${backend.dataDir}` : undefined}
    >
      {sandbox
        ? 'DEV backend (sandbox copy of prod data) · clicks still act on real sessions'
        : 'Dev UI on the PROD backend (:8420) · real data'}
    </div>
  )
}
