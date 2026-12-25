/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'

vi.mock('mermaid', () => ({ default: { initialize: vi.fn(), render: vi.fn() } }))
vi.mock('@uiw/react-markdown-preview', () => ({ default: () => null }))
vi.mock('../hooks/useTheme', () => ({ useTheme: () => ({ theme: 'dark' }) }))
vi.mock('../hooks/useMediaQuery', () => ({ useIsDesktop: () => true }))

import FileBrowser from './FileBrowser'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  sessionStorage.clear()
})

function setup({ touch = false, available = true, refuse = '' } = {}) {
  const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
    const u = String(url)
    if (u.endsWith('/editor')) return { ok: true, json: async () => ({ available, name: 'zed' }) }
    if (u.endsWith('/files'))
      return {
        ok: true,
        json: async () => ({ files: [{ path: 'notes.md', type: 'file', size: 20 }] }),
      }
    if (u.endsWith('/open-in-editor'))
      return refuse
        ? { ok: false, json: async () => ({ detail: refuse }) }
        : { ok: true, json: async () => ({ status: 'opened' }) }
    return {
      ok: true,
      json: async () => ({ content: '# hi', language: 'markdown', path: 'notes.md' }),
    }
  })
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: touch && q === '(pointer: coarse)' }))
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  )
  render(<FileBrowser sessionName="s" />)
  return fetchMock
}

const calls = (m: ReturnType<typeof setup>) => m.mock.calls.map((c) => String(c[0]))

describe('Open in Zed button', () => {
  it('opens the session folder plus the open file on a desktop', async () => {
    const fetchMock = setup()
    fireEvent.click(await screen.findByText('notes.md'))
    await screen.findByTestId('copy-file')
    fireEvent.click(await screen.findByTestId('open-in-editor'))

    await waitFor(() =>
      expect(calls(fetchMock).some((u) => u.endsWith('/open-in-editor'))).toBe(true)
    )
    const post = fetchMock.mock.calls.find((c) => String(c[0]).endsWith('/open-in-editor'))!
    expect(JSON.parse(String(post[1]?.body))).toEqual({ path: 'notes.md' })
    expect(screen.getByTestId('open-in-editor').textContent).toBe('Zed')
  })

  it('is not offered on a phone or tablet', async () => {
    const fetchMock = setup({ touch: true })
    await screen.findByText('notes.md')
    expect(screen.queryByTestId('open-in-editor')).toBeNull()
    expect(calls(fetchMock).some((u) => u.endsWith('/editor'))).toBe(false)
  })

  it('is hidden when the server has no editor installed', async () => {
    const fetchMock = setup({ available: false })
    await screen.findByText('notes.md')
    await waitFor(() => expect(calls(fetchMock).some((u) => u.endsWith('/editor'))).toBe(true))
    expect(screen.queryByTestId('open-in-editor')).toBeNull()
  })

  it("says the server's reason when it can't open", async () => {
    setup({ refuse: "zed can't open here: no desktop session to open a window on" })
    fireEvent.click(await screen.findByTestId('open-in-editor'))
    await waitFor(() =>
      expect(screen.getByTestId('open-in-editor').textContent).toBe(
        "zed can't open here: no desktop session to open a window on"
      )
    )
  })
})
