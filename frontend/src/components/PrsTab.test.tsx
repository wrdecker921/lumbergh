/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import PrsTab from './PrsTab'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const row = (number: number, title: string, extra: object = {}) => ({
  number,
  title,
  author: 'pat',
  createdAt: '2026-12-08T10:00:00Z',
  updatedAt: '2026-12-09T10:00:00Z',
  draft: false,
  head: `b${number}`,
  base: 'main',
  url: `https://github.com/x/y/pull/${number}`,
  own: false,
  additions: 51,
  deletions: 4,
  tag: '',
  ...extra,
})

function stub(inbox: object, job: object | null = null) {
  const calls: { url: string; method: string; body: Record<string, unknown> | null }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({
        url: String(url),
        method,
        body: init?.body ? JSON.parse(String(init.body)) : null,
      })
      const u = String(url)
      const data =
        u.includes('/prs?') || u.endsWith('/prs')
          ? inbox
          : u.endsWith('/review')
            ? { job, loop: null, folder: null, worktrees: [], checks: [], recentCommits: [] }
            : { job: null }
      return { ok: true, json: async () => data }
    })
  )
  return calls
}

const INBOX = {
  available: true,
  waiting: [row(101, 'Docs update', { tag: 'team' }), row(7, 'Asked of me', { tag: '' })],
  reviewed: [row(12, 'Needs fixes', { tag: 'you requested changes' })],
  other: [row(9, 'Another one'), row(8, 'A draft', { draft: true }), row(5, 'Mine', { own: true })],
}

describe('The PRs tab', () => {
  it('groups the PRs, tags why, shows size, and hides drafts', async () => {
    const waiting = vi.fn()
    stub(INBOX)
    render(<PrsTab sessionName="pulse" onWaiting={waiting} />)
    const tab = await screen.findByTestId('prs-tab')
    await screen.findByTestId('prs-waiting')
    expect(tab.textContent).toMatch(
      /Waiting on you · 2.*#101.*Docs update.*team.*You reviewed, not approved to merge yet · 1.*#12.*you requested changes.*Other open · 2.*#9/s
    )
    expect(screen.getByTestId('pr-tag-101').textContent).toBe('team')
    expect(screen.getByTestId('pr-row-101').textContent).toContain('+51')
    expect(screen.getByTestId('pr-row-101').textContent).toContain('-4')
    expect(screen.queryByTestId('pr-row-8')).toBeNull()
    expect(tab.textContent).toContain('1 draft hidden')
    expect(waiting).toHaveBeenCalledWith(2)
  })

  it('reviews a row the same way as before: tests off for others, on for mine', async () => {
    const calls = stub({ ...INBOX, other: [row(37, 'My PR', { mine: true })] })
    render(<PrsTab sessionName="pulse" />)
    fireEvent.click(await screen.findByTestId('pr-review-7'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/prs/7/review'))).toBe(true))
    expect(calls.find((c) => c.url.endsWith('/prs/7/review'))!.body).toMatchObject({
      run_checks: false,
    })
    fireEvent.click(screen.getByTestId('pr-review-37'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/prs/37/review'))).toBe(true))
    expect(calls.find((c) => c.url.endsWith('/prs/37/review'))!.body).toMatchObject({
      run_checks: true,
    })
    // Nothing else is started: no worktree, no session, nothing posted to GitHub.
    expect(
      calls.filter((c) => c.method === 'POST').map((c) => c.url.replace(/.*\/api/, ''))
    ).toEqual(['/sessions/pulse/prs/7/review', '/sessions/pulse/prs/37/review'])
  })

  it("offers no review for the session's own branch", async () => {
    stub(INBOX)
    render(<PrsTab sessionName="pulse" />)
    expect((await screen.findByTestId('pr-row-5')).textContent).toContain('your branch')
    expect(screen.queryByTestId('pr-review-5')).toBeNull()
  })

  it('shows where a PR review stands on its row, and the result button at the top', async () => {
    stub(INBOX, {
      state: 'ready',
      reviewer: 'claude',
      path: '/r.md',
      review: '## Verdict\n**ship**',
      error: null,
      cost_usd: 0.1,
      duration_s: 30,
      files: [],
      pr: 101,
      owner: 'pulse',
      folder: '/c/pr-checkouts/p-pr101',
    })
    render(<PrsTab sessionName="pulse" />)
    await waitFor(() => expect(screen.getByTestId('pr-tag-101').textContent).toBe('review ready'))
    expect(await screen.findByText('Review ready')).toBeTruthy()
  })

  it('refresh asks GitHub again', async () => {
    const calls = stub(INBOX)
    render(<PrsTab sessionName="pulse" />)
    fireEvent.click(await screen.findByTestId('prs-refresh'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/prs?refresh=1'))).toBe(true))
  })

  it('is quiet when there is nothing or gh cannot list', async () => {
    stub({ available: false, waiting: [], reviewed: [], other: [], reason: 'gh is not installed' })
    render(<PrsTab sessionName="pulse" />)
    expect((await screen.findByTestId('prs-empty')).textContent).toContain(
      "Can't list pull requests: gh is not installed"
    )
    cleanup()
    stub({
      available: true,
      waiting: [],
      reviewed: [],
      other: [],
      reason: 'No open pull requests.',
    })
    render(<PrsTab sessionName="pulse" />)
    expect((await screen.findByTestId('prs-empty')).textContent).toContain('No open pull requests.')
  })

  it('shows no result button for a review of a PR that is no longer open', async () => {
    stub(INBOX, {
      state: 'sent',
      reviewer: 'claude',
      path: '/r.md',
      review: '## Verdict',
      error: null,
      cost_usd: 0.1,
      duration_s: 30,
      files: [],
      pr: 35,
      owner: 'pulse',
      folder: '/c/pr-checkouts/p-pr35',
    })
    render(<PrsTab sessionName="pulse" />)
    await screen.findByTestId('prs-waiting')
    expect(screen.queryByText('Review changes')).toBeNull()
    expect(screen.queryByText('Review sent')).toBeNull()
  })
})
