import { useEffect, useState } from 'react'
import { getApiBase } from '../config'

/** How a repo's reviews run: backend/lumbergh/review_repos.py. */
export interface Settings {
  loop: boolean
  reviewer: string
  /** null: the reviewer's own model */
  model: string | null
  final_reviewer: string
  final_model: string
  rounds: number
  checks: boolean
  finish: 'direct' | 'pr'
}

export interface Brand {
  name: string
  label: string
  models: string[]
  default_model?: string | null
  /** Why it can't be picked. */
  blocked?: string
}

export interface Info {
  settings: Settings
  brands: { reviewer: Brand[]; final_reviewer: Brand[] }
  max_rounds: number
  usable: boolean
  /** The repo they are kept for; none for a repo that is still to be made. */
  repo?: string
}

/** A session, a folder, or neither: a repo that does not exist yet gets the defaults. */
export interface Where {
  session?: string
  path?: string
}

async function problemOf(res: Response): Promise<string> {
  const data = await res.json().catch(() => null)
  return typeof data?.detail === 'string' ? data.detail : `Server returned ${res.status}`
}

/** One repo's review settings with the changes not saved yet. Null info: nothing to set here
 * (no repo picked, or a folder that is not in git). */
export function useReviewSettings({ session, path }: Where) {
  // What was asked and typed belongs to one repo: picking another leaves both behind.
  const key = JSON.stringify([session, path])
  const [loaded, setLoaded] = useState<{ key: string; info: Info } | null>(null)
  const [typed, setTyped] = useState<{ key: string; changes: Partial<Settings> } | null>(null)
  const info = loaded?.key === key ? loaded.info : null
  const changes = typed?.key === key ? typed.changes : {}

  useEffect(() => {
    if (path === '') return
    let gone = false
    // A path may be typed letter by letter.
    const timer = setTimeout(
      async () => {
        const query = new URLSearchParams()
        if (session) query.set('session', session)
        if (path) query.set('path', path)
        try {
          const res = await fetch(`${getApiBase()}/review/repos?${query}`)
          const data = res.ok ? await res.json() : null
          if (!gone && data?.brands) {
            setLoaded({ key, info: { ...data, settings: data.settings ?? data.defaults } })
          }
        } catch {
          // The dialog works without this section.
        }
      },
      path ? 400 : 0
    )
    return () => {
      gone = true
      clearTimeout(timer)
    }
  }, [session, path, key])

  /** Save what was changed, for the repo of `where`; returns what went wrong, if anything. */
  const save = async (where: Where): Promise<string | null> => {
    if (Object.keys(changes).length === 0) return null
    try {
      const res = await fetch(`${getApiBase()}/review/repos`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...where, settings: changes }),
      })
      if (!res.ok) return `Review settings not saved: ${await problemOf(res)}`
    } catch {
      return 'Review settings not saved: the server did not answer'
    }
    if (info) setLoaded({ key, info: { ...info, settings: { ...info.settings, ...changes } } })
    setTyped(null)
    return null
  }

  return {
    info,
    settings: info ? { ...info.settings, ...changes } : null,
    change: (part: Partial<Settings>) => setTyped({ key, changes: { ...changes, ...part } }),
    save,
  }
}

export type ReviewSettingsState = ReturnType<typeof useReviewSettings>
