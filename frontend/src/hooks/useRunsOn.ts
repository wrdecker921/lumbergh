import { useEffect, useState } from 'react'
import { getApiBase } from '../config'
import { runsOnLabel, type RunsOnFields } from '../utils/runsOn'

/** How often the open session re-reads what it runs on: a new session gains its model on the
 * first reply, and `/model` changes it, without a reload. */
export const RUNS_ON_REFRESH_MS = 30_000

/** The open session's "Provider · Model" label (QUA-342), or null when nothing is known.
 * Cleared on every session switch, so one session never wears another's label. */
export function useRunsOn(name: string | undefined): string | null {
  // Keyed by session, so a switch shows nothing until the new session's own answer lands.
  const [seen, setSeen] = useState<{ name: string; label: string | null } | null>(null)
  useEffect(() => {
    if (!name) return
    let live = true
    const load = () =>
      fetch(`${getApiBase()}/sessions`)
        .then((res) => res.json())
        .then((data) => {
          if (!live) return
          const rows: (RunsOnFields & { name: string })[] = data.sessions || []
          const row = rows.find((s) => s.name === name)
          setSeen({ name, label: row ? runsOnLabel(row) : null })
        })
        .catch(() => {})
    load()
    const timer = setInterval(load, RUNS_ON_REFRESH_MS)
    return () => {
      live = false
      clearInterval(timer)
    }
  }, [name])
  return seen && seen.name === name ? seen.label : null
}
