import { describe, it, expect } from 'vitest'
import { actionsFor, groupGripes, waited, type GripeRecord } from './gripeView'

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

  it('shows one sent to Linear for a week, with nothing left to do', () => {
    const at = (linear_at: number) => [g('l', 'in_linear', { linear_at })]
    expect(groupGripes(at(NOW - 6 * DAY), NOW).map((x) => x.title)).toEqual(['In Linear'])
    expect(groupGripes(at(NOW - 8 * DAY), NOW)).toEqual([])
    expect(actionsFor(g('l', 'in_linear'))).toEqual([])
  })

  it('ages shipped and dropped gripes out after a week', () => {
    const groups = groupGripes(
      [
        g('s-old', 'shipped', { shipped_at: NOW - 8 * DAY }),
        g('s-new', 'shipped', { shipped_at: NOW - DAY }),
        g('d-old', 'dropped', { updated: NOW - 9 * DAY }),
        g('d-kept-fresh', 'dropped', { updated: NOW, dropped_at: NOW - 9 * DAY }),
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
    expect(actionsFor(g('a', 'needs_a_look', { in_dev: true }))).toEqual(['undo', 'open'])
    expect(actionsFor(g('a', 'needs_a_look'))).toEqual(['drop', 'open'])
    expect(actionsFor(g('a', 'kept'))).toEqual(['unkeep'])
    expect(actionsFor(g('a', 'shipped'))).toEqual([])
  })

  it('says how long it has waited', () => {
    expect(waited(NOW - 100, NOW)).toBe('today')
    expect(waited(NOW - 3 * DAY, NOW)).toBe('3d')
    expect(waited(null, NOW)).toBe('')
  })
})
