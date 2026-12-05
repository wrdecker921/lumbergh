/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import ReapPanel from './ReapPanel'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const READY: Record<string, object> = {
  '/w/done': { landed: true, commits: null, blocker: null, processes: [], dirty: 0, session: null },
  '/w/wip': {
    landed: true,
    commits: null,
    blocker: 'dirty',
    processes: [],
    dirty: 3,
    session: null,
  },
  '/w/dev': {
    landed: false,
    commits: null,
    blocker: 'unlanded',
    processes: [{ pid: 1, cmd: 'vite' }],
    dirty: 0,
    session: null,
    protected: { reason: 'a Lumbergh dev server is running from it', auto: true },
  },
}

function setup() {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const u = String(url)
    const json = (body: object) => ({ ok: true, json: async () => body })
    if (init?.method === 'POST') return json({ status: 'removed' })
    if (u.endsWith('/sessions'))
      return json({ sessions: [{ name: 'api', alive: true, displayName: null }] })
    if (u.includes('/for-session/'))
      return json({
        repo: 'api',
        worktrees: [
          { path: '/w/done', repo: 'api', branch: 'done', state: 'orphan' },
          { path: '/w/wip', repo: 'api', branch: 'wip', state: 'orphan' },
          { path: '/w/dev', repo: 'api', branch: 'dev', state: 'orphan' },
        ],
      })
    if (u.includes('/restart-agent')) return json({ available: true, reason: null })
    const path = decodeURIComponent(u.split('path=')[1] ?? '')
    return json(READY[path])
  })
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('confirm', () => true)
  render(<ReapPanel onClose={() => {}} />)
  return fetchMock
}

const posts = (m: ReturnType<typeof setup>) =>
  m.mock.calls.filter((c) => c[1]?.method === 'POST').map((c) => JSON.parse(String(c[1]?.body)))

describe('ReapPanel', () => {
  it('lets only safe worktrees be picked until a risky one is overridden by name', async () => {
    setup()
    const safe = (await screen.findByLabelText('Select /w/done')) as HTMLInputElement
    const risky = screen.getByLabelText('Select /w/wip') as HTMLInputElement
    expect(safe.disabled).toBe(false)
    expect(risky.disabled).toBe(true)
    expect(screen.getByText(/3 uncommitted files deleted/)).toBeTruthy()

    fireEvent.click(screen.getByLabelText('Override for /w/wip'))
    expect((screen.getByLabelText('Select /w/wip') as HTMLInputElement).disabled).toBe(false)
  })

  it('removes a safe worktree without force and keeps the branch', async () => {
    const fetchMock = setup()
    fireEvent.click(await screen.findByLabelText('Select /w/done'))
    fireEvent.click(screen.getByTestId('reap-remove'))

    await waitFor(() =>
      expect(posts(fetchMock)).toEqual([{ path: '/w/done', force: false, rm_branch: false }])
    )
  })

  it('forces only an overridden risky worktree', async () => {
    const fetchMock = setup()
    fireEvent.click(await screen.findByLabelText('Override for /w/wip'))
    fireEvent.click(screen.getByLabelText('Select /w/wip'))
    fireEvent.click(screen.getByTestId('reap-remove'))

    await waitFor(() =>
      expect(posts(fetchMock)).toEqual([{ path: '/w/wip', force: true, rm_branch: false }])
    )
  })
})

describe('ReapPanel protection', () => {
  it('shows a protected worktree with its reason and no way to select or override it', async () => {
    setup()
    expect(
      await screen.findByText(/Protected: a Lumbergh dev server is running from it/)
    ).toBeTruthy()
    expect(screen.queryByLabelText('Select /w/dev')).toBeNull()
    expect(screen.queryByLabelText('Override for /w/dev')).toBeNull()
    expect(screen.queryByText('Unprotect')).toBeNull() // automatic protection can't be lifted
  })

  it('can mark another worktree protected', async () => {
    const fetchMock = setup()
    fireEvent.click(await screen.findByLabelText('Protect /w/done'))
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          (c) =>
            String(c[0]).endsWith('/worktrees/protect') && JSON.parse(String(c[1]?.body)).protected
        )
      ).toBe(true)
    )
  })
})

describe('ReapPanel full scan', () => {
  it('lists worktrees of every known repo, marking whether a session uses them', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        const u = String(url)
        const json = (body: object) => ({ ok: true, json: async () => body })
        if (u.endsWith('/sessions')) return json({ sessions: [] })
        if (u.endsWith('/worktrees/scan'))
          return json({
            repos_scanned: 3,
            capped: false,
            worktrees: [
              { path: '/w/old', repo: 'gone', branch: 'x', state: 'orphan', session: null },
              { path: '/w/live', repo: 'api', branch: 'y', state: 'active', session: 'api-fix' },
            ],
          })
        return json(READY['/w/done'])
      })
    )
    render(<ReapPanel onClose={() => {}} />)

    expect(await screen.findByText('Scanned 3 repos.')).toBeTruthy()
    expect(screen.getByText(/gone · x · no session/)).toBeTruthy()
    expect(screen.getByText(/in use by session api-fix/)).toBeTruthy()
  })
})
