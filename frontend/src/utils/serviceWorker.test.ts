/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { keepServiceWorkerFresh } from './serviceWorker'

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('keepServiceWorkerFresh', () => {
  it('looks for a new worker every 30 minutes and when the tab comes back into view', async () => {
    vi.useFakeTimers()
    const update = vi.fn(async () => undefined)
    vi.stubGlobal('navigator', {
      serviceWorker: { getRegistration: async () => ({ update }) },
    })
    keepServiceWorkerFresh()
    await vi.advanceTimersByTimeAsync(30 * 60 * 1000)
    expect(update).toHaveBeenCalledTimes(1)
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(0)
    expect(update).toHaveBeenCalledTimes(2)
  })

  it('does nothing and throws nothing without a service worker (plain HTTP)', () => {
    vi.stubGlobal('navigator', {})
    expect(() => keepServiceWorkerFresh()).not.toThrow()
  })

  it('survives a worker container that throws', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('navigator', {
      serviceWorker: {
        getRegistration: () => {
          throw new Error('SecurityError')
        },
      },
    })
    keepServiceWorkerFresh()
    await expect(vi.advanceTimersByTimeAsync(30 * 60 * 1000)).resolves.not.toThrow()
  })
})
