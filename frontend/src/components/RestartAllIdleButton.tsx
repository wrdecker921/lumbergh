import { useState } from 'react'
import { RotateCw } from 'lucide-react'
import { getApiBase } from '../config'
import { parseSessionsPayload } from '../utils/sessionStatus'
import type { RestartAvailability } from '../utils/restartAll'
import { planRestartAll } from '../utils/restartAll'

const enc = encodeURIComponent

async function availabilityFor(name: string): Promise<RestartAvailability | null> {
  try {
    const res = await fetch(`${getApiBase()}/sessions/${enc(name)}/restart-agent`)
    return res.ok ? await res.json() : null
  } catch {
    return null
  }
}

/** Sidebar header action: Restart Claude in every idle session that can take it
 * (picks up a Claude Code update everywhere at once). Lists what will restart and
 * what's skipped before doing anything, then reports the outcome. */
export default function RestartAllIdleButton() {
  const [busy, setBusy] = useState(false)

  const run = async () => {
    setBusy(true)
    try {
      const res = await fetch(`${getApiBase()}/sessions`)
      const sessions = parseSessionsPayload(await res.json())
      const live = sessions.filter((s) => s.alive && !s.paused)
      const answers = await Promise.all(live.map((s) => availabilityFor(s.name)))
      const plan = planRestartAll(
        live,
        Object.fromEntries(live.map((s, i) => [s.name, answers[i]]))
      )
      const skipped = plan.skipped.map((x) => `  ${x.name} (${x.why})`).join('\n')
      if (plan.restart.length === 0) {
        alert(
          `No idle session can be restarted right now.${skipped ? `\n\nSkipped:\n${skipped}` : ''}`
        )
        return
      }
      const ok = confirm(
        `Restart Claude in ${plan.restart.length} idle session(s)? Each resumes its conversation.\n\n` +
          plan.restart.map((n) => `  ${n}`).join('\n') +
          (skipped ? `\n\nSkipped:\n${skipped}` : '')
      )
      if (!ok) return
      const results: string[] = []
      for (const name of plan.restart) {
        try {
          const r = await fetch(`${getApiBase()}/sessions/${enc(name)}/restart-agent`, {
            method: 'POST',
          })
          const data = await r.json().catch(() => ({}))
          results.push(
            `  ${name}: ${r.ok ? 'restarted' : `not restarted (${data.detail ?? r.status})`}`
          )
        } catch {
          results.push(`  ${name}: not restarted (server unreachable)`)
        }
      }
      alert(`Restart all idle:\n\n${results.join('\n')}`)
    } catch {
      alert('Could not load the session list')
    } finally {
      setBusy(false)
    }
  }

  return (
    <button
      onClick={run}
      disabled={busy}
      data-testid="restart-all-idle"
      title="Restart Claude in every idle session (picks up an installed update)"
      className="p-1 rounded text-text-tertiary hover:text-text-primary hover:bg-control-bg-hover transition-colors disabled:opacity-50"
    >
      <RotateCw size={14} className={busy ? 'animate-spin' : ''} />
    </button>
  )
}
