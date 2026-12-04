/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent } from '@testing-library/react'

vi.mock('mermaid', () => ({ default: { initialize: vi.fn(), render: vi.fn() } }))
vi.mock('@uiw/react-markdown-preview', () => ({ default: () => null }))
vi.mock('../hooks/useTheme', () => ({ useTheme: () => ({ theme: 'dark' }) }))
vi.mock('../hooks/useMediaQuery', () => ({ useIsDesktop: () => true }))

import FileBrowser from './FileBrowser'

const tree = {
  files: [
    { path: 'big.log', type: 'file', size: 3_200_000 },
    { path: 'small.md', type: 'file', size: 120 },
  ],
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  sessionStorage.clear()
})

function stubFetch() {
  const fetchMock = vi.fn(async (url: string) => {
    const u = String(url)
    if (u.endsWith('/files')) return { ok: true, json: async () => tree }
    return {
      ok: true,
      json: async () => ({ content: '# hi', language: 'markdown', path: u.split('/').pop() }),
    }
  })
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  )
  return fetchMock
}

const contentFetches = (m: ReturnType<typeof stubFetch>) =>
  m.mock.calls
    .map((c) => String(c[0]))
    // File bodies only: not the tree listing, nor the editor-availability check.
    .filter((u) => !u.endsWith('/files') && !u.endsWith('/editor'))

describe('FileBrowser large-file guard', () => {
  it('offers a big file instead of fetching and rendering it', async () => {
    const fetchMock = stubFetch()
    render(<FileBrowser sessionName="s" />)

    fireEvent.click(await screen.findByText('big.log'))

    expect(await screen.findByTestId('large-file')).toBeTruthy()
    expect(screen.getByText(/3\.2 MB/)).toBeTruthy()
    expect(contentFetches(fetchMock)).toEqual([])
  })

  it('renders it after "Show anyway"', async () => {
    const fetchMock = stubFetch()
    render(<FileBrowser sessionName="s" />)

    fireEvent.click(await screen.findByText('big.log'))
    fireEvent.click(await screen.findByText('Show anyway'))

    await screen.findByTestId('copy-file')
    expect(contentFetches(fetchMock)).toHaveLength(1)
  })

  it('draws a huge body as capped plain text instead of highlighting it', async () => {
    const huge = Array.from({ length: 60_000 }, (_, i) => `line ${i}`).join('\n')
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) =>
        String(url).endsWith('/files')
          ? { ok: true, json: async () => tree }
          : { ok: true, json: async () => ({ content: huge, language: 'text', path: 'big.log' }) }
      )
    )
    vi.stubGlobal('matchMedia', () => ({ matches: false }))
    render(<FileBrowser sessionName="s" />)

    fireEvent.click(await screen.findByText('big.log'))
    fireEvent.click(await screen.findByText('Show anyway'))

    expect(await screen.findByTestId('plain-large-preview')).toBeTruthy()
    expect(screen.getByText(/60,000 lines\): highlighting is off/)).toBeTruthy()
  })

  it('opens a small file straight away', async () => {
    const fetchMock = stubFetch()
    render(<FileBrowser sessionName="s" />)

    fireEvent.click(await screen.findByText('small.md'))

    await screen.findByTestId('copy-file')
    expect(screen.queryByTestId('large-file')).toBeNull()
    expect(contentFetches(fetchMock)).toHaveLength(1)
  })
})
