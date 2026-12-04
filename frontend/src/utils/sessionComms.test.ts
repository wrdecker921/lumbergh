import { describe, it, expect } from 'vitest'
import { commMarks } from './sessionComms'
import type { SessionBase } from './sessionStatus'

const s = (name: string, idleState: SessionBase['idleState'] = 'idle'): SessionBase => ({
  name,
  alive: true,
  displayName: null,
  idleState,
})
const now = 1_000_000 * 1000

describe('commMarks', () => {
  it('marks the sender out and the receiver in', () => {
    const marks = commMarks(
      [{ from: 'lumbergh', to: 'chapparal', at: 1_000_000 - 10 }],
      [s('lumbergh'), s('chapparal')],
      now
    )

    expect(marks.get('lumbergh')).toEqual([{ dir: 'out', peer: 'chapparal', at: 999_990, pair: 0 }])
    expect(marks.get('chapparal')).toEqual([{ dir: 'in', peer: 'lumbergh', at: 999_990, pair: 0 }])
  })

  it('drops a send older than a minute once the receiver has rested', () => {
    const marks = commMarks([{ from: 'a', to: 'b', at: 1_000_000 - 120 }], [s('a'), s('b')], now)

    expect(marks.size).toBe(0)
  })

  it('keeps an older send while the receiver is still working on it', () => {
    const marks = commMarks(
      [{ from: 'a', to: 'b', at: 1_000_000 - 600 }],
      [s('a'), s('b', 'working')],
      now
    )

    expect(marks.get('b')?.[0].dir).toBe('in')
  })

  it('marks only the receiver when the sender is not a live session', () => {
    const marks = commMarks([{ from: null, to: 'b', at: 1_000_000 - 5 }], [s('b')], now)

    expect([...marks.keys()]).toEqual(['b'])
  })

  it('keeps only the newest send per pair', () => {
    const marks = commMarks(
      [
        { from: 'a', to: 'b', at: 1_000_000 - 50 },
        { from: 'a', to: 'b', at: 1_000_000 - 5 },
      ],
      [s('a'), s('b')],
      now
    )

    expect(marks.get('b')).toHaveLength(1)
    expect(marks.get('b')?.[0].at).toBe(999_995)
  })
})

describe('commMarks pairs', () => {
  it('gives both ends of a conversation the same pair, oldest conversation first', () => {
    const marks = commMarks(
      [
        { from: 'c', to: 'd', at: 1_000_000 - 5 },
        { from: 'a', to: 'b', at: 1_000_000 - 20 },
      ],
      [s('a'), s('b'), s('c'), s('d')],
      now
    )

    expect(marks.get('a')?.[0].pair).toBe(0)
    expect(marks.get('b')?.[0].pair).toBe(0)
    expect(marks.get('c')?.[0].pair).toBe(1)
    expect(marks.get('d')?.[0].pair).toBe(1)
  })
})
