import { describe, it, expect } from 'vitest'
import { arrangeTodos, gripeGroup, gripeId, gripeRow } from './gripeTodos'

const T = (id: string) => `Ticket: /h/lb-inbox/tickets/20261218-03162${id}-b96f.md`
const row = (text: string, opts: { done?: boolean; d?: string } = {}) => ({
  text,
  done: opts.done ?? false,
  description: opts.d ?? null,
})

describe('gripe todos', () => {
  it('reads the status from the prefix, only with a ticket', () => {
    expect(gripeGroup(row('Ready to try [S]: x', { d: T('1') }))).toBe('ready')
    expect(gripeGroup(row('Needs a look [M]: x', { d: T('1') }))).toBe('look')
    expect(gripeGroup(row('Waiting to be tested [S]: x', { d: T('1') }))).toBe('waiting')
    expect(gripeGroup(row('Ready to try [S]: x'))).toBeNull()
    expect(gripeId(row('x', { d: T('1') }))).toBe('20261218-031621-b96f')
  })

  it('puts other todos first, gripes in status order, done last', () => {
    const list = [
      row('Needs a look [S]: d', { d: T('4') }),
      row('done thing', { done: true }),
      row('Ready to try [S]: c', { d: T('3') }),
      row('plain todo'),
      row('Gripe, needs Billy [S]: a', { d: T('1') }),
      row('Working on gripe [S]: b', { d: T('2') }),
    ]
    expect(arrangeTodos(list).map((t) => t.text[0])).toEqual(['p', 'G', 'W', 'R', 'N', 'd'])
  })

  it('heads each group once and offers undo when ready', () => {
    const a = row('Ready to try [S]: a', { d: T('1') })
    const b = row('Ready to try [S]: b', { d: T('2') })
    expect(gripeRow(a, row('plain'), true)).toEqual({
      heading: 'ready',
      undoId: '20261218-031621-b96f',
    })
    expect(gripeRow(b, a, true).heading).toBeNull()
    expect(gripeRow(row('Working on gripe [S]: w', { d: T('3') }), null, true).undoId).toBeNull()
  })

  it('offers undo on any gripe still in dev, and never on a ticked one', () => {
    const look = row('Needs a look [S]: a', {
      d: `${T('1')}\nWhy: tests failed\nIn dev: yes, Undo takes it out`,
    })
    expect(gripeRow(look, null, true).undoId).toBe('20261218-031621-b96f')
    expect(gripeRow(row('Needs a look [S]: b', { d: T('2') }), null, true).undoId).toBeNull()
    expect(gripeRow({ ...look, done: true }, null, true).undoId).toBeNull()
  })

  it('is a plain todo where the gripe flow does not run', () => {
    const a = row('Ready to try [S]: a', { d: T('1') })
    expect(gripeRow(a, null, false)).toEqual({ heading: null, undoId: null })
  })
})
