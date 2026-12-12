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
  tags: [],
  ci: 'passing',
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

const box = (groups: Record<string, object[]>, extra: object = {}) => ({
  available: true,
  groups: [
    ['needs', 'Needs you'],
    ['author', 'Waiting on others'],
    ['approved', 'Approved, not merged'],
    ['merged', 'Merged (last 12 hours)'],
    ['other', 'Other open'],
  ]
    .concat([['stale', 'Stale (7d+)']])
    .sort((a) => (a[0] === 'stale' ? -1 : 0))
    .map(([key, title]) => ({ key, title, rows: groups[key] ?? [] })),
  needs: [...(groups.stale ?? []), ...(groups.needs ?? [])].filter(
    (r) => (r as { move?: boolean }).move
  ).length,
  drafts_hidden: 0,
  ...extra,
})

const INBOX = box(
  {
    stale: [
      row(102, 'Old one, approved by me', { tags: ['you approved'] }),
      row(103, 'Old one, asked of me', { tags: ['requested'], move: true }),
    ],
    needs: [
      row(101, 'Docs update', {
        move: true,
        tags: ['back to you'],
        detail: '2 new commits, 3/3 threads resolved',
        ci: 'failing',
      }),
      row(7, 'Asked of me', { tags: ['requested'], ci: 'running', move: true }),
    ],
    author: [row(12, 'Needs fixes', { tags: ['you asked for changes'] })],
    approved: [row(30, 'Ready', { tags: ['approved'], approved: true })],
    merged: [row(31, 'Landed', { tags: ['merged', 'you'], mergedAt: '2026-12-12T10:00:00Z' })],
    other: [row(9, 'Another one'), row(5, 'Mine', { own: true })],
  },
  { drafts_hidden: 1 }
)

describe('The PRs tab', () => {
  it('puts what needs me first, with why, size, CI, and the drafts count', async () => {
    const needs = vi.fn()
    stub(INBOX)
    render(<PrsTab sessionName="demo" onWaiting={needs} />)
    const tab = await screen.findByTestId('prs-tab')
    await screen.findByTestId('prs-needs')
    expect(tab.textContent).toMatch(
      /Stale \(7d\+\) · 2.*#102.*you approved.*#103.*requested.*Needs you · 2.*#101.*back to you.*2 new commits, 3\/3 threads resolved.*#7.*requested.*Waiting on others · 1.*#12.*Approved, not merged · 1.*#30.*Merged \(last 12 hours\) · 1.*#31.*merged.*you.*Other open · 2.*#9/s
    )
    expect(screen.getByTestId('pr-ci-101').getAttribute('aria-label')).toBe('CI failing')
    expect(screen.getByTestId('pr-ci-7').getAttribute('aria-label')).toBe('CI running')
    expect(screen.getByTestId('pr-row-101').textContent).toContain('+51')
    expect(tab.textContent).toContain('1 draft hidden')
    // My move counts wherever it is listed: 103 in Stale, 101 and 7 in Needs you.
    expect(needs).toHaveBeenCalledWith(3)
    expect(screen.getByTestId('pr-row-103').dataset.move).toBe('yes')
    expect(screen.getByTestId('pr-row-102').dataset.move).toBeUndefined()
  })

  it('offers no review for a merged PR', async () => {
    stub(INBOX)
    render(<PrsTab sessionName="demo" />)
    await screen.findByTestId('pr-row-31')
    expect(screen.queryByTestId('pr-review-31')).toBeNull()
  })

  it('reviews a row the same way as before: tests off for others, on for mine', async () => {
    const calls = stub(
      box({ needs: [row(7, 'Asked of me')], other: [row(37, 'My PR', { mine: true })] })
    )
    render(<PrsTab sessionName="demo" />)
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
    ).toEqual(['/sessions/demo/prs/7/review', '/sessions/demo/prs/37/review'])
  })

  it("offers no review for the session's own branch", async () => {
    stub(INBOX)
    render(<PrsTab sessionName="demo" />)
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
      owner: 'demo',
      folder: '/c/pr-checkouts/demo-pr101',
    })
    render(<PrsTab sessionName="demo" />)
    await waitFor(() =>
      expect(screen.getAllByTestId('pr-tag-101')[0].textContent).toBe('review ready')
    )
    expect(await screen.findByText('Review ready')).toBeTruthy()
  })

  it('refresh asks GitHub again', async () => {
    const calls = stub(INBOX)
    render(<PrsTab sessionName="demo" />)
    fireEvent.click(await screen.findByTestId('prs-refresh'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/prs?refresh=1'))).toBe(true))
  })

  it('is quiet when there is nothing or gh cannot list', async () => {
    stub({ ...box({}), available: false, reason: 'gh is not installed' })
    render(<PrsTab sessionName="demo" />)
    expect((await screen.findByTestId('prs-empty')).textContent).toContain(
      "Can't list pull requests: gh is not installed"
    )
    cleanup()
    stub(box({}, { reason: 'No open pull requests.' }))
    render(<PrsTab sessionName="demo" />)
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
      owner: 'demo',
      folder: '/c/pr-checkouts/demo-pr35',
    })
    render(<PrsTab sessionName="demo" />)
    await screen.findByTestId('prs-needs')
    expect(screen.queryByText('Review changes')).toBeNull()
    expect(screen.queryByText('Review sent')).toBeNull()
  })
})
