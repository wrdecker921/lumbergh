import type { SessionBase } from './sessionStatus'

export interface RestartAvailability {
  available: boolean
  reason: string | null
}

export interface RestartPlan {
  restart: string[]
  skipped: { name: string; why: string }[]
}

/** Which live sessions "Restart all idle" will restart, and why the others won't:
 * only idle ones the server says can be light-restarted (so never a busy session or
 * one running remote control). Sessions the server couldn't answer for are skipped. */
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
    else if (s.idleState !== 'idle')
      plan.skipped.push({ name: s.name, why: s.idleState ?? 'state unknown' })
    else plan.restart.push(s.name)
  }
  return plan
}
