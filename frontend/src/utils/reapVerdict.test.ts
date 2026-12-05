import { describe, it, expect } from 'vitest'
import { reapVerdict } from './reapVerdict'
import type { Readiness } from './reapVerdict'

const base: Readiness = {
  landed: true,
  commits: null,
  blocker: null,
  processes: [],
  dirty: 0,
  session: null,
}

describe('reapVerdict', () => {
  it('calls a clean, landed, idle worktree safe', () => {
    expect(reapVerdict(base)).toEqual({ safe: true, losses: [], needsForce: false })
  })

  it('names uncommitted files and needs force', () => {
    const v = reapVerdict({ ...base, blocker: 'dirty', dirty: 3 })
    expect(v).toEqual({ safe: false, losses: ['3 uncommitted files deleted'], needsForce: true })
  })

  it('names unlanded commits, running processes and the session it would close', () => {
    const v = reapVerdict({
      ...base,
      landed: false,
      blocker: 'unlanded',
      commits: 2,
      processes: [{ pid: 1, cmd: 'vite' }],
      session: 'api-fix',
    })
    expect(v.losses).toEqual([
      '2 commits not merged anywhere',
      '1 running process stopped',
      'session "api-fix" closed',
    ])
    expect(v.safe).toBe(false)
  })

  it('treats an unknown landing as risky', () => {
    expect(reapVerdict({ ...base, landed: null, blocker: 'unknown' }).safe).toBe(false)
  })
})
