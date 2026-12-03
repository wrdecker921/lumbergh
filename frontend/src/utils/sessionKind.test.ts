import { describe, it, expect } from 'vitest'
import { ruleKind, sessionKind } from './sessionKind'

describe('ruleKind', () => {
  it.each([
    ['bill', null, 'coordinator'],
    ['remote-control', '/home/u/projects', 'coordinator'],
    ['proj-coordinator', null, 'coordinator'],
    ['notes', '/home/u/projects/second-brain-journal', 'journal'],
    ['daily-journal', null, 'journal'],
    ['explore-auth', null, 'research'],
    ['market-research', null, 'research'],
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
