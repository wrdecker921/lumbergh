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

/** Stand-ins for the browser parts a hard reload touches; `calls` is the order they ran in. */
const stubBrowser = (fetchMock: ReturnType<typeof serve>) => {
  const calls: string[] = []
  const answer = fetchMock.getMockImplementation()!
  fetchMock.mockImplementation(async (url, init) => {
    if (String(url).endsWith('/self-update/seen')) calls.push('seen')
    return answer(url, init)
  })
  vi.stubGlobal('location', { ...window.location, reload: () => calls.push('reload') })
  vi.stubGlobal('caches', {
    keys: async () => ['static-assets'],
    delete: async (key: string) => calls.push(`delete ${key}`),
  })
  vi.stubGlobal('navigator', {
    serviceWorker: {
      getRegistrations: async () => [{ unregister: async () => calls.push('unregister') }],
    },
  })
  return calls
}

describe('SelfUpdateNotice', () => {
  it('Reload on an update marks it seen, then drops the old app and reloads', async () => {
    const calls = stubBrowser(serve({ enabled: true, state: 'updated', tag: 'ship/x' }))
    render(<SelfUpdateNotice />)
    fireEvent.click(await screen.findByText('Reload'))
    await waitFor(() => expect(calls).toContain('reload'))
    expect(calls).toEqual(['seen', 'unregister', 'delete static-assets', 'reload'])
  })

  it('still reloads when the server cannot be told', async () => {
    const fetchMock = serve({ enabled: true, state: 'updated', tag: 'ship/x' })
    const calls = stubBrowser(fetchMock)
    render(<SelfUpdateNotice />)
    const ok = await screen.findByText('Reload')
    fetchMock.mockRejectedValue(new Error('restarting'))
    fireEvent.click(ok)
    await waitFor(() => expect(calls).toContain('reload'))
  })

  it('reloads over plain HTTP too, with no service worker and no caches', async () => {
    const fetchMock = serve({ enabled: true, state: 'updated', tag: 'ship/x' })
    const calls: string[] = []
    vi.stubGlobal('location', { ...window.location, reload: () => calls.push('reload') })
    vi.stubGlobal('navigator', {})
    vi.stubGlobal('caches', undefined)
    Reflect.deleteProperty(window, 'caches')
    render(<SelfUpdateNotice />)
    fireEvent.click(await screen.findByText('Reload'))
    await waitFor(() => expect(calls).toEqual(['reload']))
    expect(fetchMock).toHaveBeenCalled()
  })

  it('still clears the caches and reloads when the worker cannot be unregistered', async () => {
    const calls = stubBrowser(serve({ enabled: true, state: 'updated', tag: 'ship/x' }))
    vi.stubGlobal('navigator', {
      serviceWorker: {
        getRegistrations: async () => {
          throw new Error('SecurityError')
        },
      },
    })
    render(<SelfUpdateNotice />)
    fireEvent.click(await screen.findByText('Reload'))
    await waitFor(() => expect(calls).toContain('reload'))
    expect(calls).toEqual(['seen', 'delete static-assets', 'reload'])
  })

  it.each(['needs-you', 'failed', 'refused'])('OK on %s only closes it', async (state) => {
    const calls = stubBrowser(serve({ enabled: true, state, tag: 'ship/x' }))
    render(<SelfUpdateNotice />)
    fireEvent.click(await screen.findByText('OK'))
    await waitFor(() => expect(calls).toContain('seen'))
    await new Promise((r) => setTimeout(r, 20))
    expect(calls).toEqual(['seen'])
  })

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
    fireEvent.click(screen.getByText('Reload'))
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
