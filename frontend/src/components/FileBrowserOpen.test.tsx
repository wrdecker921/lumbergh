/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'

vi.mock('mermaid', () => ({ default: { initialize: vi.fn(), render: vi.fn() } }))
vi.mock('@uiw/react-markdown-preview', () => ({ default: () => null }))
vi.mock('../hooks/useTheme', () => ({ useTheme: () => ({ theme: 'dark' }) }))
vi.mock('../hooks/useMediaQuery', () => ({ useIsDesktop: () => true }))

import FileBrowser from './FileBrowser'

const tree = {
  files: [
    { path: 'big.log', type: 'file', size: 3_200_000 },
    { path: 'small.md', type: 'file', size: 120 },
    { path: 'src', type: 'directory' },
    { path: 'src/deep', type: 'directory' },
    { path: 'src/deep/app.ts', type: 'file', size: 80 },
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

describe('FileBrowser opened from a path in the terminal', () => {
  it('opens the file asked for, each time it is asked, with its folders open', async () => {
    const fetchMock = stubFetch()
    const { rerender } = render(
      <FileBrowser sessionName="s" openRequest={{ session: 's', path: 'src/deep/app.ts', n: 1 }} />
    )
    const names = () => screen.queryAllByTestId('file-entry').map((e) => e.textContent ?? '')
    await vi.waitFor(() => expect(names().some((n) => n.includes('app.ts'))).toBe(true))
    expect(contentFetches(fetchMock).map((u) => u.split('/api')[1])).toEqual([
      '/sessions/s/files/src%2Fdeep%2Fapp.ts',
    ])
    rerender(
      <FileBrowser sessionName="s" openRequest={{ session: 's', path: 'src/deep/app.ts', n: 1 }} />
    )
    expect(contentFetches(fetchMock)).toHaveLength(1)
    rerender(<FileBrowser sessionName="s" openRequest={{ session: 's', path: 'small.md', n: 2 }} />)
    await vi.waitFor(() => expect(contentFetches(fetchMock)).toHaveLength(2))
  })

  it('opens nothing asked for in another session, and says when it has opened one', async () => {
    const fetchMock = stubFetch()
    const onOpened = vi.fn()
    const { rerender } = render(
      <FileBrowser
        sessionName="b"
        openRequest={{ session: 'a', path: 'small.md', n: 1 }}
        onOpened={onOpened}
      />
    )
    await vi.waitFor(() => expect(screen.queryAllByTestId('file-entry').length).toBeGreaterThan(0))
    expect(contentFetches(fetchMock)).toEqual([])
    expect(onOpened).not.toHaveBeenCalled()
    rerender(
      <FileBrowser
        sessionName="b"
        openRequest={{ session: 'b', path: 'small.md', n: 2 }}
        onOpened={onOpened}
      />
    )
    await vi.waitFor(() => expect(contentFetches(fetchMock)).toHaveLength(1))
    expect(onOpened).toHaveBeenCalledTimes(1)
  })

  it('asks before a huge file, also when the click opened the Files tab', async () => {
    const fetchMock = stubFetch()
    render(<FileBrowser sessionName="s" openRequest={{ session: 's', path: 'big.log', n: 1 }} />)
    await vi.waitFor(() =>
      expect(
        screen.queryAllByTestId('file-entry').some((e) => e.textContent?.includes('big.log'))
      ).toBe(true)
    )
    await new Promise((r) => setTimeout(r, 50))
    expect(contentFetches(fetchMock)).toEqual([])
  })

  it('says so when the file is gone by then', async () => {
    stubFetch()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) =>
        String(url).endsWith('/files')
          ? { ok: true, json: async () => tree }
          : { ok: false, status: 404, json: async () => ({}) }
      )
    )
    render(
      <FileBrowser sessionName="s" openRequest={{ session: 's', path: 'src/deep/app.ts', n: 1 }} />
    )
    await vi.waitFor(() => expect(document.body.textContent).toContain('HTTP 404'))
  })

  it('scrolls a code file to the line asked for and marks it', async () => {
    stubFetch()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) =>
        String(url).endsWith('/files')
          ? { ok: true, json: async () => tree }
          : {
              ok: true,
              json: async () => ({
                content: Array.from({ length: 200 }, (_, i) => `line ${i + 1}`).join('\n'),
                language: 'typescript',
                path: 'src/deep/app.ts',
              }),
            }
      )
    )
    render(
      <FileBrowser
        sessionName="s"
        openRequest={{ session: 's', path: 'src/deep/app.ts', n: 1, line: 120 }}
      />
    )
    await vi.waitFor(() =>
      expect(document.querySelector('pre code')?.getAttribute('style') ?? '').toContain('2380px')
    )
  })
})
