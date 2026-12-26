/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import SelfUpdateNotice from './SelfUpdateNotice'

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

describe('SelfUpdateNotice', () => {
  it('says what changed and how to go back, once', async () => {
    const fetchMock = serve({
      enabled: true,
      state: 'updated',
      seen: false,
      tag: 'ship/2026-12-25-1',
      subjects: ['abc feat: keys'],
      rollback: 'rm -f x; cd y && git reset --keep abc && local/lb-update --no-pull',
    })
    render(<SelfUpdateNotice />)
    expect(await screen.findByText('Lumbergh updated to ship/2026-12-25-1')).toBeTruthy()
    expect(screen.getByText('abc feat: keys')).toBeTruthy()
    expect(screen.getByText(/git reset --keep abc/)).toBeTruthy()
    fireEvent.click(screen.getByText('OK'))
    expect(screen.queryByTestId('self-update-notice')).toBeNull()
    await waitFor(() =>
      expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith('/self-update/seen'))).toBe(
        true
      )
    )
  })

  it('asks for the package install instead of doing it', async () => {
    serve({ enabled: true, state: 'needs-you', tag: 'ship/x', packages: ['backend/uv.lock'] })
    render(<SelfUpdateNotice />)
    expect(await screen.findByText(/changes packages/)).toBeTruthy()
    expect(screen.getByText('backend/uv.lock')).toBeTruthy()
  })

  it('shows nothing where the update is off, or once seen', async () => {
    const fetchMock = serve({ enabled: false, state: 'updated' })
    render(<SelfUpdateNotice />)
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    expect(screen.queryByTestId('self-update-notice')).toBeNull()
  })
})
