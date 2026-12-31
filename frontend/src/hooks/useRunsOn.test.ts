/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import { useRunsOn, RUNS_ON_REFRESH_MS } from './useRunsOn'

let rows: Record<string, unknown>[] = []
let pending: (() => void)[] = []
let hold = false

beforeEach(() => {
  vi.useFakeTimers()
  rows = []
  pending = []
  hold = false
  vi.stubGlobal(
    'fetch',
    vi.fn(() => {
      const snapshot = rows
      const body = { json: () => Promise.resolve({ sessions: snapshot }) }
      if (!hold) return Promise.resolve(body)
      return new Promise((resolve) => pending.push(() => resolve(body)))
    })
  )
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const flush = () => act(() => vi.advanceTimersByTimeAsync(0))

describe('useRunsOn', () => {
  it('shows the model once the session has one, without a reload', async () => {
    rows = [{ name: 'a', agent: 'claude-code', model: null }]
    const { result } = renderHook(() => useRunsOn('a'))
    await flush()
    expect(result.current).toBe('Claude Code')
    rows = [{ name: 'a', agent: 'claude-code', model: 'claude-opus-5-5' }]
    await act(() => vi.advanceTimersByTimeAsync(RUNS_ON_REFRESH_MS))
    expect(result.current).toBe('Claude Code · Opus 5.5')
  })

  it("never shows the last session's label on the next one", async () => {
    rows = [
      { name: 'a', agent: 'claude-code', model: 'claude-opus-5-5' },
      { name: 'orphan', agent: null },
    ]
    const { result, rerender } = renderHook(({ n }) => useRunsOn(n), { initialProps: { n: 'a' } })
    await flush()
    expect(result.current).toBe('Claude Code · Opus 5.5')
    rerender({ n: 'orphan' })
    expect(result.current).toBeNull()
    await flush()
    expect(result.current).toBeNull()
  })

  it('drops a late answer for the session it left', async () => {
    rows = [
      { name: 'a', agent: 'claude-code', model: 'claude-opus-5-5' },
      { name: 'b', agent: 'agy' },
    ]
    hold = true
    const { result, rerender } = renderHook(({ n }) => useRunsOn(n), { initialProps: { n: 'a' } })
    rerender({ n: 'b' })
    pending[1]()
    await flush()
    expect(result.current).toBe('Antigravity CLI')
    pending[0]() // a's slow answer lands after the switch
    await flush()
    expect(result.current).toBe('Antigravity CLI')
  })
})
