import type { SessionBase } from './sessionStatus'

export interface RestartAvailability {
  available: boolean
  reason: string | null
  /** Work this Claude scheduled for itself (a soak's check-ins); a restart cancels it. */
  scheduled?: string[]
}

export interface RestartPlan {
  restart: string[]
  skipped: { name: string; why: string }[]
}

/** Which live sessions "Restart all idle" will restart, and why the others won't:
 * only idle ones the server says can be light-restarted (so never a busy session or
 * one running remote control), and never one with work it scheduled for itself (a
 * restart would cancel its soak check-ins). Sessions the server couldn't answer for
 * are skipped. */
export function planRestartAll(
  sessions: SessionBase[],
  availability: Record<string, RestartAvailability | null>
): RestartPlan {
  const plan: RestartPlan = { restart: [], skipped: [] }
  for (const s of sessions) {
    if (!s.alive || s.paused) continue
    const a = availability[s.name]
    if (!a) plan.skipped.push({ name: s.name, why: 'could not check' })
    else if (!a.available) plan.skipped.push({ name: s.name, why: a.reason ?? 'not restartable' })
    else if (a.scheduled?.length)
      plan.skipped.push({ name: s.name, why: `has scheduled work: ${a.scheduled.join('; ')}` })
    else if (s.idleState !== 'idle')
      plan.skipped.push({ name: s.name, why: s.idleState ?? 'state unknown' })
    else plan.restart.push(s.name)
  }
  return plan
}
