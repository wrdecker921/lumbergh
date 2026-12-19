import { describe, it, expect } from 'vitest'
import { actionsFor, askFor, groupGripes, labelFor, waited, type GripeRecord } from './gripeView'

const NOW = 1_800_000_000
const DAY = 86_400
const g = (id: string, status: string, extra: Partial<GripeRecord> = {}): GripeRecord => ({
  id,
  title: id,
  size: 'S',
  status,
  branch: null,
  session: null,
  summary: null,
  how_to_check: null,
  why: null,
  in_dev: false,
  created: NOW - DAY,
  updated: NOW,
  merged_at: null,
  kept_at: null,
  shipped_at: null,
  ...extra,
})

describe('gripes view', () => {
  it('groups in the flow order, oldest first, and leaves empty groups out', () => {
    const groups = groupGripes(
      [
        g('k', 'kept', { kept_at: NOW - 3 * DAY, in_dev: true }),
        g('n2', 'new', { created: NOW - 100 }),
        g('r', 'ready_to_try', { in_dev: true }),
        g('n1', 'new', { created: NOW - 5 * DAY }),
      ],
      NOW
    )
    expect(groups.map((x) => x.key)).toEqual(['needs', 'ready', 'kept'])
    expect(groups[0].rows.map((x) => x.id)).toEqual(['n1', 'n2'])
    expect(groups[2].title).toBe('In dev, waiting for your OK to ship')
  })

  it('puts a finished gripe that is not tested yet in its own group', () => {
    const groups = groupGripes([g('w', 'waiting'), g('b', 'working'), g('q', 'queued')], NOW)
    expect(groups.map((x) => x.title)).toEqual([
      'Waiting to start',
      'Working',
      'Waiting to be tested',
    ])
  })

  it('keeps features in a group of their own, however old, until he launches or drops them', () => {
    const old = { created: NOW - 400 * DAY, updated: NOW - 400 * DAY }
    const groups = groupGripes([g('f', 'feature', old), g('n', 'new'), g('q', 'queued')], NOW)
    expect(groups.map((x) => x.title)).toEqual(['Needs you', 'Features', 'Waiting to start'])
    expect(groups[1].rows).toHaveLength(1)
    expect(actionsFor(g('f', 'feature'))).toEqual(['linear', 'launch', 'drop'])
  })

  it('leaves out one sent to Linear, but not one with a status it does not know', () => {
    const sent = { ...g('l', 'in_linear'), linear_at: NOW - DAY } // as the backend sends it
    const groups = groupGripes([sent, g('u', 'no_such_status')], NOW)
    expect(groups.map((x) => [x.key, x.rows.map((r) => r.id)])).toEqual([['look', ['u']]])
  })

  it('ages shipped and dropped gripes out after 48 hours', () => {
    const groups = groupGripes(
      [
        g('s-old', 'shipped', { shipped_at: NOW - 2 * DAY - 60 }),
        g('s-new', 'shipped', { shipped_at: NOW - 2 * DAY + 60 }),
        g('d-old', 'dropped', { updated: NOW - 3 * DAY }),
        g('d-kept-fresh', 'dropped', { updated: NOW, dropped_at: NOW - 3 * DAY }),
      ],
      NOW
    )
    expect(groups.flatMap((x) => x.rows.map((r) => r.id))).toEqual(['s-new'])
  })

  it('offers the next step for where each one stands', () => {
    expect(actionsFor(g('a', 'new'))).toEqual(['launch', 'drop'])
    expect(actionsFor(g('a', 'queued'))).toEqual(['launch', 'drop'])
    expect(actionsFor(g('a', 'working'))).toEqual(['open', 'drop'])
    expect(actionsFor(g('a', 'waiting'))).toEqual(['open', 'drop'])
    expect(actionsFor(g('a', 'ready_to_try', { in_dev: true }))).toEqual(['keep', 'undo', 'open'])
    expect(actionsFor(g('a', 'needs_a_look', { in_dev: true }))).toEqual(['keep', 'undo', 'open'])
    expect(actionsFor(g('a', 'needs_a_look'))).toEqual(['drop', 'open'])
    expect(actionsFor(g('a', 'kept'))).toEqual(['unkeep'])
    expect(actionsFor(g('a', 'shipped'))).toEqual([])
  })

  it('says how long it has waited', () => {
    expect(waited(NOW - 100, NOW)).toBe('today')
    expect(waited(NOW - 3 * DAY, NOW)).toBe('3d')
    expect(waited(null, NOW)).toBe('')
  })

  it('offers both ways on when a second version waits behind one in dev', () => {
    const second = { merge: true, head: 'abc' }
    const held = g('h', 'needs_a_look', { in_dev: true, second })
    expect(actionsFor(held)).toEqual(['merge', 'keep', 'undo', 'open'])
    expect(labelFor(held, 'keep')).toBe('Keep the first')
    expect(labelFor(g('r', 'ready_to_try'), 'keep')).toBe('Keep')
    // A follow-up that got stuck leaves the one in dev his to keep.
    expect(actionsFor(g('n', 'needs_a_look', { in_dev: true }))).toEqual(['keep', 'undo', 'open'])
    // Both say which version this row showed.
    expect(askFor(held, 'merge')).toEqual({ choice: 'merge', body: { head: 'abc' } })
    expect(askFor(held, 'keep')).toEqual({ choice: 'keep_first', body: { head: 'abc' } })
    expect(askFor(g('r', 'ready_to_try'), 'keep')).toEqual({ choice: 'keep', body: {} })
    expect(askFor(g('r', 'ready_to_try', { version: 'v1' }), 'keep').body).toEqual({ head: 'v1' })
    // Nothing of it in dev: there is no first one to keep, only one that needs his OK or a hand.
    const only = g('x', 'needs_a_look', { second })
    expect(actionsFor(only)).toEqual(['merge', 'drop', 'open'])
    expect(labelFor(only, 'merge')).toBe('Merge it')
    expect(actionsFor(g('y', 'needs_a_look', { second: { merge: false, head: 'abc' } }))).toEqual([
      'drop',
      'open',
    ])
  })
})
