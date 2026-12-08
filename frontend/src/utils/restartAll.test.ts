import { describe, it, expect } from 'vitest'
import { planRestartAll } from './restartAll'
import type { SessionBase } from './sessionStatus'

const s = (name: string, idleState: SessionBase['idleState'], over: Partial<SessionBase> = {}) =>
  ({ name, alive: true, displayName: null, idleState, ...over }) as SessionBase
const ok = { available: true, reason: null }

describe('planRestartAll', () => {
  it('restarts idle eligible sessions and explains every skip', () => {
    const plan = planRestartAll(
      [
        s('api', 'idle'),
        s('web', 'working'),
        s('remote-control', 'idle'),
        s('docs', 'idle'),
        s('gone', 'idle', { alive: false }),
      ],
      {
        api: ok,
        web: ok,
        'remote-control': { available: false, reason: 'runs remote control' },
        docs: null,
      }
    )
    expect(plan.restart).toEqual(['api'])
    expect(plan.skipped).toEqual([
      { name: 'web', why: 'working' },
      { name: 'remote-control', why: 'runs remote control' },
      { name: 'docs', why: 'could not check' },
    ])
  })
})

describe('planRestartAll with scheduled work', () => {
  it('skips a session that scheduled check-ins for itself and says what', () => {
    const plan = planRestartAll([s('soak', 'idle'), s('api', 'idle')], {
      soak: { ...ok, scheduled: ['recurring check-in (7 * * * *): check the soak'] },
      api: ok,
    })
    expect(plan.restart).toEqual(['api'])
    expect(plan.skipped).toEqual([
      { name: 'soak', why: 'has scheduled work: recurring check-in (7 * * * *): check the soak' },
    ])
  })
})
