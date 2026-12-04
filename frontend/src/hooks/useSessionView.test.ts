/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, afterEach } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import { useSessionView } from './useSessionView'
import { SHOWN_CONTROLS } from '../utils/uiTrim'

afterEach(() => localStorage.clear())

const altV = () =>
  window.dispatchEvent(new KeyboardEvent('keydown', { altKey: true, code: 'KeyV' }))

describe('useSessionView with the Conv/Term switch trimmed', () => {
  it('opens in the terminal even when the saved preference was the conversation', () => {
    localStorage.setItem('lumbergh:sessionView', 'conv')
    const { result } = renderHook(() => useSessionView())
    expect(result.current.view).toBe('term')
  })

  it('ignores Alt+V, so nothing can flip to a view with no way back', () => {
    const { result } = renderHook(() => useSessionView())
    act(altV)
    expect(result.current.view).toBe('term')
  })

  it('honours the saved view and Alt+V again when the flag is on', () => {
    SHOWN_CONTROLS.viewToggle = true
    try {
      localStorage.setItem('lumbergh:sessionView', 'conv')
      const { result } = renderHook(() => useSessionView())
      expect(result.current.view).toBe('conv')
      act(altV)
      expect(result.current.view).toBe('term')
    } finally {
      SHOWN_CONTROLS.viewToggle = false
    }
  })
})
