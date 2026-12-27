/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import ShipWatchNotice from './ShipWatchNotice'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const serve = (body: object) => {
  const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => ({
    ok: true,
    json: async () => body,
  }))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('ShipWatchNotice', () => {
  it('says a merged PR shipped, with what changed and the rollback branch', async () => {
    const fetchMock = serve({
      enabled: true,
      state: 'shipped',
      seen: false,
      pr: 3,
      tag: 'ship/2026-12-27-2',
      subjects: ['abc feat: x'],
      rollback: 'rollback/prod-before-abc1234-2026-12-27',
    })
    render(<ShipWatchNotice />)
    expect(
      await screen.findByText('PR #3 merged on GitHub, shipped as ship/2026-12-27-2')
    ).toBeTruthy()
    expect(screen.getByText('abc feat: x')).toBeTruthy()
    expect(screen.getByText('rollback/prod-before-abc1234-2026-12-27')).toBeTruthy()
    fireEvent.click(screen.getByText('OK'))
    expect(screen.queryByTestId('ship-watch-notice')).toBeNull()
    await waitFor(() =>
      expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith('/ship-watch/seen'))).toBe(true)
    )
  })

  it('says why a merge was not shipped, and can look again', async () => {
    const fetchMock = serve({
      enabled: true,
      state: 'refused',
      pr: 4,
      reason: 'PR #4 was merged by someone, not you',
    })
    render(<ShipWatchNotice />)
    expect(await screen.findByText(/was not shipped: PR #4 was merged by someone/)).toBeTruthy()
    fireEvent.click(screen.getByText('Look again'))
    await waitFor(() =>
      expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith('/ship-watch/retry'))).toBe(
        true
      )
    )
  })

  it('says a merged PR is waiting for the word', async () => {
    serve({ enabled: true, mode: 'notify', state: 'waiting', pr: 5, subjects: ['d1 fix: y'] })
    render(<ShipWatchNotice />)
    expect(
      await screen.findByText(
        'PR #5 merged on GitHub is waiting: say "ship" in the chat to finish it'
      )
    ).toBeTruthy()
    expect(screen.getByText('d1 fix: y')).toBeTruthy()
    expect(screen.queryByText('Look again')).toBeNull()
  })

  it('shows nothing where the watcher is off', async () => {
    const fetchMock = serve({ enabled: false, state: 'shipped' })
    render(<ShipWatchNotice />)
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    expect(screen.queryByTestId('ship-watch-notice')).toBeNull()
  })
})
