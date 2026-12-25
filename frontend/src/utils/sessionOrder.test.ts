import { describe, it, expect } from 'vitest'
import {
  orderSessionsForNavigator,
  adjacentSessionName,
  navigatorGroups,
  explorerGroups,
  worktreeRepoFromPath,
  nextAskingSessionName,
} from './sessionOrder'
import type { SessionBase } from './sessionStatus'

function session(name: string, overrides: Partial<SessionBase> = {}): SessionBase {
  return { name, alive: true, displayName: null, ...overrides }
}

describe('orderSessionsForNavigator', () => {
  it('puts bill first, then starred, then the rest, each name-sorted', () => {
    const ordered = orderSessionsForNavigator([
      session('docs'),
      session('web', { theOne: true }),
      session('bill'),
      session('db'),
      session('api', { theOne: true }),
    ])

    expect(ordered.map((s) => s.name)).toEqual(['bill', 'api', 'web', 'db', 'docs'])
  })

  it('excludes dead and paused sessions', () => {
    const ordered = orderSessionsForNavigator([
      session('api'),
      session('db', { alive: false }),
      session('docs', { paused: true }),
    ])

    expect(ordered.map((s) => s.name)).toEqual(['api'])
  })

  it('omits bill when there is no bill session', () => {
    const ordered = orderSessionsForNavigator([session('web'), session('api')])

    expect(ordered.map((s) => s.name)).toEqual(['api', 'web'])
  })

  it('trails each worker directly behind its parent', () => {
    const ordered = orderSessionsForNavigator([
      session('docs'),
      session('api-fix', { role: 'worker', parent: 'api' }),
      session('api'),
      session('api-docs', { role: 'worker', parent: 'api' }),
    ])

    expect(ordered.map((s) => s.name)).toEqual(['api', 'api-docs', 'api-fix', 'docs'])
  })

  it('keeps a worker beside a starred parent instead of demoting it', () => {
    const groups = navigatorGroups([
      session('api', { theOne: true }),
      session('api-fix', { role: 'worker', parent: 'api' }),
      session('docs'),
    ])

    expect(groups.starred.map((s) => s.name)).toEqual(['api', 'api-fix'])
    expect(groups.rest.map((s) => s.name)).toEqual(['docs'])
  })

  it('adopts a worker whose recorded parent died into the session on its repo', () => {
    const ordered = orderSessionsForNavigator([
      session('mom_work'),
      session('lumbergh', { workdir: '/src/lumbergh' }),
      session('badge-fix', {
        role: 'worker',
        parent: 'zen-verify-htop',
        worktreeParentRepo: '/src/lumbergh',
      }),
      session('aio'),
    ])

    expect(ordered.map((s) => s.name)).toEqual(['aio', 'lumbergh', 'badge-fix', 'mom_work'])
  })

  it('promotes an orphan worker to a top-level session', () => {
    const ordered = orderSessionsForNavigator([
      session('stray', { role: 'worker', parent: 'gone', worktreeParentRepo: '/src/vanished' }),
      session('api'),
    ])

    expect(ordered.map((s) => s.name)).toEqual(['api', 'stray'])
  })
})

describe('navigatorGroups', () => {
  it('splits bill, starred, and the rest', () => {
    const groups = navigatorGroups([
      session('bill'),
      session('web', { theOne: true }),
      session('db'),
    ])

    expect(groups.bill?.name).toBe('bill')
    expect(groups.starred.map((s) => s.name)).toEqual(['web'])
    expect(groups.rest.map((s) => s.name)).toEqual(['db'])
  })

  it('has no bill when none is running', () => {
    expect(navigatorGroups([session('api')]).bill).toBeNull()
  })
})

describe('adjacentSessionName', () => {
  const ordered = orderSessionsForNavigator([session('bill'), session('api'), session('db')])

  it('steps to the neighbour in each direction', () => {
    expect(adjacentSessionName(ordered, 'api', 'next')).toBe('db')
    expect(adjacentSessionName(ordered, 'api', 'prev')).toBe('bill')
  })

  it('wraps past the last entry', () => {
    expect(adjacentSessionName(ordered, 'db', 'next')).toBe('bill')
  })

  it('wraps before the first entry', () => {
    expect(adjacentSessionName(ordered, 'bill', 'prev')).toBe('db')
  })

  it('returns null when there is nowhere else to go', () => {
    const alone = orderSessionsForNavigator([session('api')])

    expect(adjacentSessionName(alone, 'api', 'next')).toBeNull()
    expect(adjacentSessionName(alone, 'api', 'prev')).toBeNull()
  })

  it('returns null when the current session is not in the list', () => {
    expect(adjacentSessionName(ordered, 'ghost', 'next')).toBeNull()
  })
})

describe('explorerGroups', () => {
  const kinds = (g: ReturnType<typeof explorerGroups>) =>
    g.map((x) => [x.kind, x.rows.map((r) => (r.parent ? `└${r.session.name}` : r.session.name))])

  it('groups by kind in Coordinator, Code, Research, Journal order with bill leading', () => {
    const groups = explorerGroups([
      session('second-brain-journal'),
      session('lumbergh', { workdir: '/p/lumbergh' }),
      session('explore-x'),
      session('remote-control'),
      session('bill'),
      session('chapparal', { theOne: true }),
    ])

    expect(kinds(groups)).toEqual([
      ['coordinator', ['bill', 'remote-control']],
      ['code', ['chapparal', 'lumbergh']],
      ['research', ['explore-x']],
      ['journal', ['second-brain-journal']],
    ])
  })

  it('nests a worker under its parent and gives it the parent kind', () => {
    const groups = explorerGroups([
      session('journal', { workdir: '/p/journal' }),
      session('fix-typos', { role: 'worker', parent: 'journal' }),
    ])

    expect(kinds(groups)).toEqual([['journal', ['journal', '└fix-typos']]])
  })

  it('nests a non-worker session whose worktreeParentRepo is a live session repo', () => {
    const groups = explorerGroups([
      session('lumbergh', { workdir: '/p/lumbergh' }),
      session('lb-feature', { workdir: '/p/wt/feature', worktreeParentRepo: '/p/lumbergh' }),
    ])

    expect(kinds(groups)).toEqual([['code', ['lumbergh', '└lb-feature']]])
  })

  it('nests by the <repo>-worktrees/ sibling path pattern', () => {
    const groups = explorerGroups([
      session('lumbergh', { workdir: '/p/lumbergh' }),
      session('zzz', { workdir: '/p/lumbergh-worktrees/explorer' }),
      session('aaa'),
    ])

    expect(kinds(groups)).toEqual([['code', ['aaa', 'lumbergh', '└zzz']]])
  })

  it('applies the kind resolver it is given', () => {
    const groups = explorerGroups([session('api'), session('web')], (s) =>
      s.name === 'web' ? 'research' : 'code'
    )

    expect(kinds(groups)).toEqual([
      ['code', ['api']],
      ['research', ['web']],
    ])
  })

  it('is the order Alt+Arrow walks', () => {
    const sessions = [
      session('notes-journal'),
      session('api'),
      session('remote-control'),
      session('bill'),
    ]
    expect(orderSessionsForNavigator(sessions).map((s) => s.name)).toEqual([
      'bill',
      'remote-control',
      'api',
      'notes-journal',
    ])
  })
})

describe('worktreeRepoFromPath', () => {
  it.each([
    ['/p/lumbergh-worktrees/x', '/p/lumbergh'],
    ['/p/lumbergh.worktrees/x', '/p/lumbergh'],
    ['/p/lumbergh/.worktrees/x', '/p/lumbergh'],
    ['/p/lumbergh/.claude/worktrees/x', '/p/lumbergh'],
    ['/p/lumbergh', null],
    ['/p/lumbergh-dev', null],
    [null, null],
  ])('%s -> %s', (path, repo) => {
    expect(worktreeRepoFromPath(path)).toBe(repo)
  })
})

describe('the keys to the sessions that need you', () => {
  const asking = (name: string) => session(name, { idleState: 'blocked' } as Partial<SessionBase>)
  const ordered = [session('a'), asking('b'), session('c'), asking('d'), session('e')]

  it('Alt+Down goes to the next one that needs you, wrapping, never staying put', () => {
    expect(nextAskingSessionName(ordered, 'a', 'next')).toBe('b')
    expect(nextAskingSessionName(ordered, 'b', 'next')).toBe('d')
    expect(nextAskingSessionName(ordered, 'd', 'next')).toBe('b')
    expect(nextAskingSessionName(ordered, 'c', 'prev')).toBe('b')
    expect(nextAskingSessionName(ordered, 'a', 'prev')).toBe('d')
  })

  it('finds nothing when no other session needs you', () => {
    expect(nextAskingSessionName([session('a'), asking('b')], 'b', 'next')).toBeNull()
    expect(nextAskingSessionName([session('a'), session('b')], 'a', 'next')).toBeNull()
  })
})
