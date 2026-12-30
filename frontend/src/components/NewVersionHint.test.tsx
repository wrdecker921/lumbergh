/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, act } from '@testing-library/react'
import NewVersionHint from './NewVersionHint'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

/** A stand-in service worker container that can say a new worker took over. */
const worker = (controller: object | null) => {
  const sw = new EventTarget() as EventTarget & { controller: object | null }
  sw.controller = controller
  vi.stubGlobal('navigator', { serviceWorker: sw })
  return sw
}

describe('NewVersionHint', () => {
  it('shows on the first takeover of a page loaded past a worker another tab keeps', async () => {
    const sw = worker(null)
    Object.assign(sw, { getRegistration: async () => ({ active: {} }) })
    render(<NewVersionHint />)
    await act(async () => {})
    act(() => {
      sw.dispatchEvent(new Event('controllerchange'))
    })
    expect(screen.getByTestId('new-version-hint')).toBeTruthy()
  })

  it('shows when a new worker takes over a page an older one controlled', () => {
    const sw = worker({})
    render(<NewVersionHint />)
    expect(screen.queryByTestId('new-version-hint')).toBeNull()
    act(() => {
      sw.dispatchEvent(new Event('controllerchange'))
    })
    expect(screen.getByTestId('new-version-hint')).toBeTruthy()
  })

  it('stays away on the first install, and shows on the next takeover after it', () => {
    const sw = worker(null) // a first visit, or a page just hard-reloaded
    render(<NewVersionHint />)
    act(() => {
      sw.dispatchEvent(new Event('controllerchange'))
    })
    expect(screen.queryByTestId('new-version-hint')).toBeNull()
    act(() => {
      sw.dispatchEvent(new Event('controllerchange')) // the next ship
    })
    expect(screen.getByTestId('new-version-hint')).toBeTruthy()
  })

  it('shows when a piece of the app loaded on use is gone', () => {
    worker(null)
    render(<NewVersionHint />)
    act(() => {
      window.dispatchEvent(new Event('vite:preloadError'))
    })
    expect(screen.getByTestId('new-version-hint')).toBeTruthy()
  })

  it('never reloads by itself; Reload does, Later only hides it', () => {
    const reload = vi.fn()
    vi.stubGlobal('location', { ...window.location, reload })
    const sw = worker({})
    render(<NewVersionHint />)
    act(() => {
      sw.dispatchEvent(new Event('controllerchange'))
    })
    expect(reload).not.toHaveBeenCalled()
    fireEvent.click(screen.getByText('Later'))
    expect(screen.queryByTestId('new-version-hint')).toBeNull()
    act(() => {
      sw.dispatchEvent(new Event('controllerchange'))
    })
    fireEvent.click(screen.getByText('Reload'))
    return vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1))
  })
})
