import { describe, it, expect } from 'vitest'
import { planKindMigration, ruleKind, sessionKind } from './sessionKind'

describe('ruleKind', () => {
  it.each([
    ['bill', null, 'coordinator'],
    ['remote-control', '/home/u/projects', 'coordinator'],
    ['proj-coordinator', null, 'coordinator'],
    ['notes', '/home/u/projects/second-brain-journal', 'journal'],
    ['daily-journal', null, 'journal'],
    ['explore-auth', null, 'research'],
    ['market-research', null, 'research'],
    ['friction', null, 'upkeep'],
    ['tickets', '/home/u/projects/lumbergh-friction', 'upkeep'],
    ['lumbergh', '/home/u/projects/lumbergh', 'code'],
    ['kricanovo', null, 'code'],
  ])('%s (%s) is %s', (name, workdir, kind) => {
    expect(ruleKind({ name, workdir })).toBe(kind)
  })

  it('matches on the workdir basename when the name says nothing', () => {
    expect(ruleKind({ name: 'sb', workdir: '/x/second-brain/' })).toBe('journal')
  })

  it('does not treat "explore" mid-name as research', () => {
    expect(ruleKind({ name: 'file-explorer-ui', workdir: null })).toBe('code')
  })
})

describe('sessionKind', () => {
  it('lets a per-browser override beat the rules', () => {
    expect(sessionKind({ name: 'lumbergh' }, { lumbergh: 'research' })).toBe('research')
  })

  it('ignores an override that is not a known kind', () => {
    const bogus = { lumbergh: 'nonsense' } as unknown as Record<string, 'code'>
    expect(sessionKind({ name: 'lumbergh' }, bogus)).toBe('code')
  })
})

describe('server-stored groups', () => {
  it('lets a group pinned on the server beat both the rules and this browser', () => {
    expect(sessionKind({ name: 'lumbergh', kind: 'journal' }, { lumbergh: 'research' })).toBe(
      'journal'
    )
  })

  it('ignores old browser picks once the server stores groups', () => {
    expect(sessionKind({ name: 'lumbergh', kind: null }, { lumbergh: 'research' })).toBe('code')
  })

  it('still honours browser picks against an older server without the field', () => {
    expect(sessionKind({ name: 'lumbergh' }, { lumbergh: 'research' })).toBe('research')
  })
})

describe('planKindMigration', () => {
  it('pushes picks the server lacks, drops ones it settles, waits on absent sessions', () => {
    const plan = planKindMigration(
      [
        { name: 'a', kind: null },
        { name: 'b', kind: 'code' },
      ],
      { a: 'research', b: 'journal', gone: 'journal' }
    )
    expect(plan).toEqual({ push: [{ name: 'a', kind: 'research' }], drop: ['b'] })
  })

  it('does nothing against a server that does not store groups', () => {
    expect(planKindMigration([{ name: 'a' }], { a: 'research' })).toEqual({ push: [], drop: [] })
  })
})
