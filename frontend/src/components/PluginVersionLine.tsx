import { useEffect, useState } from 'react'
import { getApiBase } from '../config'

/** One line for the one plugin a machine follows (QUA-326, backend plugin_follow.py):
 * the version Claude has installed, the newest signed release Lumbergh has checked, and an
 * Update button that runs Claude Code's own plugin update. Nothing where it is off. */
interface Status {
  enabled: boolean
  plugin: string
  installed?: string | null
  verified?: { version?: string | null; tag?: string | null }
  pointsAtCopy?: boolean
  updateAvailable?: boolean
}

export default function PluginVersionLine() {
  const [s, setS] = useState<Status | null>(null)
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)

  const load = () =>
    fetch(`${getApiBase()}/plugin-follow`)
      .then((r) => (r.ok ? r.json() : null))
      .then(setS)
      .catch(() => {})
  useEffect(() => {
    load()
  }, [])

  if (!s?.enabled) return null
  const checked = s.verified?.version ?? 'none yet'
  const onUpdate = async () => {
    setBusy(true)
    try {
      const r = await fetch(`${getApiBase()}/plugin-follow/update`, { method: 'POST' })
      const body = await r.json().catch(() => null)
      setNote(typeof body?.detail === 'string' ? body.detail : r.ok ? 'done' : 'failed')
    } catch {
      setNote('failed')
    }
    setBusy(false)
    load()
  }
  return (
    <div data-testid="plugin-version" className="flex items-center gap-2 text-sm">
      <span className="text-text-secondary">
        {s.plugin} plugin: installed {s.installed ?? 'not installed'}, newest signed {checked}
        {s.pointsAtCopy === false && ' (marketplace does not point at the checked copy)'}
      </span>
      {s.updateAvailable && (
        <button
          type="button"
          onClick={onUpdate}
          disabled={busy}
          className="px-2 py-0.5 text-xs bg-action hover:bg-action/80 text-white rounded"
        >
          Update
        </button>
      )}
      {note && <span className="text-xs text-text-tertiary">{note}</span>}
    </div>
  )
}
