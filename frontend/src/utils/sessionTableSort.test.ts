import { describe, it, expect } from 'vitest'
import { lastActiveAt, sortSessionRows } from './sessionTableSort'

const row = (name: string, over: Record<string, unknown> = {}) => ({
  session: { name, alive: true, displayName: null, idleState: 'idle' as const, ...over },
})

const names = (rows: { session: { name: string } }[]) => rows.map((r) => r.session.name)

describe('sortSessionRows', () => {
  const rows = [
    row('quiet', { lastUsedAt: '2026-12-01T00:00:00Z' }),
    row('busy', { idleState: 'working', lastUsedAt: '2026-12-04T00:00:00Z' }),
    row('stuck', { idleState: 'blocked', lastUsedAt: '2026-12-02T00:00:00Z' }),
    row('done', { unseen: true, lastUsedAt: '2026-12-03T00:00:00Z' }),
  ]

  it('puts what needs you first, then working, done, idle', () => {
    expect(names(sortSessionRows(rows, { key: 'status', dir: 'asc' }, 0))).toEqual([
      'stuck',
      'busy',
      'done',
      'quiet',
    ])
  })

  it('sorts last active most recent first, and reverses on desc', () => {
    expect(names(sortSessionRows(rows, { key: 'active', dir: 'asc' }, 0))).toEqual([
      'busy',
      'done',
      'stuck',
      'quiet',
    ])
    expect(names(sortSessionRows(rows, { key: 'active', dir: 'desc' }, 0))[0]).toBe('quiet')
  })

  it('sorts names A-Z by display name', () => {
    expect(names(sortSessionRows(rows, { key: 'name', dir: 'asc' }, 0))).toEqual([
      'busy',
      'done',
      'quiet',
      'stuck',
    ])
  })
})

describe('lastActiveAt', () => {
  it('takes the later of last opened and hook-reported activity', () => {
    const opened = '2026-12-04T00:00:00Z'
    const worked = '2026-12-06T00:00:00Z'
    expect(lastActiveAt({ lastUsedAt: opened, lastActivityAt: worked })).toBe(worked)
    expect(lastActiveAt({ lastUsedAt: worked, lastActivityAt: opened })).toBe(worked)
    expect(lastActiveAt({ lastUsedAt: opened })).toBe(opened)
    expect(lastActiveAt({ lastActivityAt: worked })).toBe(worked)
    expect(lastActiveAt({})).toBeNull()
  })

  it('sorts by it', () => {
    const rows = [
      row('opened-recently', { lastUsedAt: '2026-12-05T00:00:00Z' }),
      row('busy-hooked', {
        lastUsedAt: '2026-12-01T00:00:00Z',
        lastActivityAt: '2026-12-06T00:00:00Z',
      }),
    ]
    expect(names(sortSessionRows(rows, { key: 'active', dir: 'asc' }, 0))).toEqual([
      'busy-hooked',
      'opened-recently',
    ])
  })
})
