/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { ThemeProvider } from '../hooks/useTheme'
import { render, screen, cleanup, fireEvent, waitFor, act } from '@testing-library/react'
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
    ['mine', 'Yours, awaiting review'],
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

/** A review quoting a PR description that tries everything. */
const HOSTILE = [
  'Request changes. R1 **holds** [a](javascript:alert(1)) <img src="https://x.example/p.png">',
  '**hi**<!--rehype:style=background:url(https://x.example/p.png);position:fixed-->',
  '<table background="https://x.example/p.png"><tr><td class="fixed inset-0">over</td></tr></table>',
  '<p class="fixed inset-0" style="position:fixed">over</p>',
  '![p](https://x.example/p.png)',
].join('\n\n')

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
    expect(screen.queryByTestId('pr-tick-31')).toBeNull()
  })

  it('shows pushed commits in Merged: kind chips, fold label, count, time, no tick', async () => {
    stub(
      box({
        merged: [
          row(31, 'A merged PR', { mergedAt: '2026-12-09T09:00:00Z', tags: ['merged'] }),
          {
            ...row(0, 'Weekly category checks that teach the categorizer'),
            kind: 'push',
            number: null,
            label: 'QUA-320',
            commits: 16,
            head: 'a1b2c3d4e5',
            url: 'https://github.com/x/y/commit/a1b2c3d4e5',
            mergedAt: '2026-12-09T09:15:00Z',
            ci: '',
          },
        ],
        other: [row(9, 'An open PR, no chip')],
      })
    )
    render(<PrsTab sessionName="demo" />)
    const pushed = await screen.findByTestId('push-row-a1b2c3d4e5')
    expect(pushed.textContent).toContain('PUSHED')
    expect(pushed.textContent).toContain('16 commits')
    const link = screen.getByText('QUA-320')
    expect(link.getAttribute('href')).toBe('https://github.com/x/y/commit/a1b2c3d4e5')
    // The section header counts every row, and a push row offers no tick or review.
    expect(screen.getByText(/Merged \(last 12 hours\)/).textContent).toContain('· 2')
    expect(pushed.querySelector('input[type="checkbox"]')).toBeNull()
    // The merged PR says its kind too; rows outside Merged say none.
    expect(screen.getByTestId('pr-row-31').textContent).toContain('PR')
    expect(screen.getByTestId('pr-row-9').querySelector('[data-testid="kind-pr"]')).toBeNull()
  })

  it('reviews ticked PRs through the queue only: tests off for others, on for mine', async () => {
    const q = stubQueue(
      [],
      null,
      box({ needs: [row(7, 'Asked of me')], other: [row(37, 'My PR', { mine: true })] })
    )
    render(<PrsTab sessionName="demo" />)
    await screen.findByTestId('pr-tick-7')
    expect(screen.queryByText('Review')).toBeNull() // no button on a row
    fireEvent.click(screen.getByTestId('pr-tick-7'))
    fireEvent.click(screen.getByTestId('pr-tick-37'))
    fireEvent.click(screen.getByTestId('prs-queue'))
    await waitFor(() => expect(q.posts).toHaveLength(1))
    expect(q.posts[0].url).toMatch(/\/sessions\/demo\/prs\/queue$/)
    expect(q.posts[0].body).toEqual({
      prs: [
        { number: 7, title: 'Asked of me', run_checks: false },
        { number: 37, title: 'My PR', run_checks: true },
      ],
    })
  })

  it("offers no review for the session's own branch", async () => {
    stub(INBOX)
    render(<PrsTab sessionName="demo" />)
    expect((await screen.findByTestId('pr-row-5')).textContent).toContain('your branch')
    expect(screen.queryByTestId('pr-tick-5')).toBeNull()
  })

  it('refresh asks GitHub again', async () => {
    const calls = stub(INBOX)
    render(<PrsTab sessionName="demo" />)
    fireEvent.click(await screen.findByTestId('prs-refresh'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/prs?refresh=1'))).toBe(true))
  })

  const ago = (min: number) => new Date(Date.now() - min * 60_000 - 500).toISOString()

  it('says how old the list is, and asks GitHub by itself only after an hour', async () => {
    const calls = stub({ ...INBOX, fetched_at: ago(12) })
    render(<PrsTab sessionName="demo" />)
    expect((await screen.findByTestId('prs-since')).textContent).toBe('updated 12m ago')
    expect(calls.some((c) => c.url.includes('refresh=1'))).toBe(false)
    cleanup()
    const later = stub({ ...INBOX, fetched_at: ago(61) })
    render(<PrsTab sessionName="demo" />)
    // Shown at once, and refreshed meanwhile: nobody waits for it.
    expect((await screen.findByTestId('prs-since')).textContent).toBe('updated 1h ago')
    await waitFor(() => expect(later.filter((c) => c.url.includes('refresh=1'))).toHaveLength(1))
  })

  it("picks up the repo's newer shared list each minute, without asking GitHub", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const calls = stub({ ...INBOX, fetched_at: ago(30) })
      render(<PrsTab sessionName="demo" />)
      await screen.findByTestId('pr-row-7')
      expect(screen.getByTestId('prs-since').textContent).toBe('updated 30m ago')
      // Another worktree of the repo refreshed the server's list meanwhile.
      const newer = stub(box({ needs: [row(44, 'New one')] }, { fetched_at: ago(0) }))
      await act(() => vi.advanceTimersByTimeAsync(60_000))
      await waitFor(() => expect(screen.getByTestId('pr-row-44')).toBeTruthy())
      expect(screen.queryByTestId('pr-row-7')).toBeNull()
      // Stamped a minute ago on the test's moved clock: the shared list's age, not 31m.
      expect(screen.getByTestId('prs-since').textContent).toBe('updated 1m ago')
      expect([...calls, ...newer].some((c) => c.url.includes('refresh=1'))).toBe(false)
      // An older list than the tab's is not taken.
      stub(box({ needs: [row(55, 'Stale copy')] }, { fetched_at: ago(90) }))
      await act(() => vi.advanceTimersByTimeAsync(60_000))
      expect(screen.getByTestId('pr-row-44')).toBeTruthy()
      expect(screen.queryByTestId('pr-row-55')).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('a refresh that ends after leaving the tab says nothing to the next session', async () => {
    stub({ ...INBOX, fetched_at: ago(5) })
    const waiting = vi.fn()
    const { unmount } = render(<PrsTab sessionName="demo" onWaiting={waiting} />)
    await screen.findByTestId('pr-row-7')
    let answer = () => {}
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        await new Promise<void>((r) => (answer = r))
        return { ok: true, json: async () => ({ ...INBOX, needs: 9 }) }
      })
    )
    fireEvent.click(screen.getByTestId('prs-refresh'))
    unmount()
    answer()
    await new Promise((r) => setTimeout(r, 30))
    expect(waiting).not.toHaveBeenCalledWith(9)
  })

  it('keeps the list when a refresh does not work, and says so', async () => {
    stub({ ...INBOX, fetched_at: ago(5) })
    render(<PrsTab sessionName="demo" />)
    await screen.findByTestId('pr-row-7')
    stub({ ...box({}), available: false, reason: 'no internet' })
    fireEvent.click(screen.getByTestId('prs-refresh'))
    expect(await screen.findByText('Could not refresh: no internet')).toBeTruthy()
    expect(screen.getByTestId('pr-row-7')).toBeTruthy()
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

  it('shows no single-review result button, whatever the last review was', async () => {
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

  // The queue: ticks, one button, a small state per row.

  /** The tab's own answers plus a queue the test can change; `asked` counts its GETs. */
  function stubQueue(items: object[], problem: string | null = null, inbox: object = INBOX) {
    const inboxCalls = stub(inbox)
    const rest = fetch as unknown as (url: string, init?: RequestInit) => Promise<unknown>
    const q = { items, problem, asked: 0, posts: [] as { url: string; body: unknown }[] }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        if (!String(url).includes('/prs/queue')) return rest(url, init)
        if (init?.method === 'POST')
          q.posts.push({ url: String(url), body: JSON.parse(String(init.body)) })
        else q.asked += 1
        return { ok: true, json: async () => ({ items: q.items, problem: q.problem }) }
      })
    )
    return Object.assign(q, { inboxCalls })
  }
  const item = (number: number, state: string, extra: object = {}) => ({
    number,
    title: `PR ${number}`,
    state,
    note: null,
    session: null,
    ...extra,
  })

  it('queues the ticked PRs with one button, which shows only when something is ticked', async () => {
    const q = stubQueue([])
    render(<PrsTab sessionName="demo" />)
    fireEvent.click(await screen.findByTestId('pr-tick-7'))
    fireEvent.click(screen.getByTestId('pr-tick-9'))
    fireEvent.click(screen.getByTestId('pr-tick-12'))
    fireEvent.click(screen.getByTestId('pr-tick-12'))
    // Nothing to tick on a merged PR or the session's own branch.
    expect(screen.queryByTestId('pr-tick-31')).toBeNull()
    expect(screen.queryByTestId('pr-tick-5')).toBeNull()
    expect(screen.getByTestId('prs-queue').textContent).toBe('Review 2')
    q.items = [item(7, 'first_pass'), item(9, 'queued')]
    fireEvent.click(screen.getByTestId('prs-queue'))
    await waitFor(() =>
      expect(screen.getByTestId('pr-queue-state-7').textContent).toBe('first pass…')
    )
    expect(q.posts[0].body).toEqual({
      prs: [
        { number: 7, title: 'Asked of me', run_checks: false },
        { number: 9, title: 'Another one', run_checks: false },
      ],
    })
    expect(screen.queryByTestId('prs-queue')).toBeNull()
    expect(screen.queryByTestId('pr-tick-7')).toBeNull()
    // A row not queued keeps its tick box.
    expect(screen.getByTestId('pr-tick-12')).toBeTruthy()
  })

  it('opens a ready PR in its own session, finishes it, and retries a failed one', async () => {
    const open = vi.fn()
    const q = stubQueue([
      item(7, 'ready', { session: 'demo-pr7' }),
      item(9, 'failed', { note: 'first pass: usage limit reached' }),
      item(101, 'first_pass'),
      item(102, 'asking', { session: 'demo-pr102', note: 'its session stopped on a question' }),
    ])
    render(<PrsTab sessionName="demo" onOpenSession={open} />)
    expect((await screen.findByTestId('pr-queue-state-7')).textContent).toBe('ready for you')
    fireEvent.click(screen.getByTestId('pr-queue-open-7'))
    expect(open).toHaveBeenCalledWith('demo-pr7')
    expect(screen.getByTestId('pr-queue-state-102').textContent).toBe('needs you')
    expect(screen.getByTestId('pr-queue-note-9').textContent).toBe(
      'first pass: usage limit reached'
    )
    expect(screen.queryByTestId('pr-queue-done-101')).toBeNull()
    fireEvent.click(screen.getByTestId('pr-queue-retry-9'))
    q.items = []
    fireEvent.click(screen.getByTestId('pr-queue-done-7'))
    await waitFor(() => expect(screen.getByTestId('pr-tick-7')).toBeTruthy())
    expect(q.posts.map((p) => p.url.replace(/.*\/api/, ''))).toEqual([
      '/sessions/demo/prs/queue/9/retry',
      '/sessions/demo/prs/queue/7/done',
    ])
  })

  it('does not say "no review yet" beside a review the queue is doing', async () => {
    const tagged = row(9, 'Another one', { tags: ['no review yet', 'conflicts'] })
    const q = stubQueue([], null, box({ other: [tagged] }))
    render(<PrsTab sessionName="demo" />)
    const shown = () => screen.queryAllByTestId('pr-tag-9').map((t) => t.textContent)
    await waitFor(() => expect(shown()).toEqual(['no review yet', 'conflicts']))
    q.items = [item(9, 'ready', { session: 'demo-pr9' })]
    fireEvent.click(screen.getByTestId('pr-tick-9'))
    fireEvent.click(screen.getByTestId('prs-queue'))
    await waitFor(() => expect(shown()).toEqual(['conflicts']))
  })

  it('says a PR was reviewed, what came out, and opens the saved review', async () => {
    const at = new Date(Date.now() - 2 * 86_400_000 - 1000).toISOString()
    const q = stubQueue(
      [item(9, 'ready', { session: 'demo-pr9' })],
      null,
      box({
        other: [
          row(9, 'Another one', {
            tags: ['no review yet'],
            reviewed: { at, verdict: 'request changes', second: true, moved: null },
          }),
          row(10, 'Moved on', {
            reviewed: {
              at: new Date().toISOString(),
              verdict: 'ship',
              second: false,
              moved: { reviewed: 'aaaaaaa', now: 'bbbbbbb' },
            },
          }),
        ],
      })
    )
    const rest = fetch as unknown as (url: string, init?: RequestInit) => Promise<unknown>
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) =>
        String(url).endsWith('/prs/9/reviewed')
          ? {
              ok: true,
              json: async () => ({
                answer: HOSTILE,
              }),
            }
          : rest(url, init)
      )
    )
    render(<PrsTab sessionName="demo" onOpenSession={vi.fn()} />, { wrapper: ThemeProvider })
    const moved = await screen.findByTestId('pr-reviewed-10')
    expect(moved.textContent).toBe('first pass today: ship')
    expect(screen.getByTestId('pr-moved-10').textContent).toBe('new commits since')
    // While it is in the queue its own state says where it stands.
    await screen.findByTestId('pr-queue-state-9')
    expect(screen.queryByTestId('pr-reviewed-9')).toBeNull()
    const lists = q.inboxCalls.length
    q.items = []
    fireEvent.click(screen.getByTestId('pr-queue-done-9'))
    const label = await screen.findByTestId('pr-reviewed-9')
    expect(label.textContent).toBe('reviewed 2d ago: request changes')
    expect(screen.queryByTestId('pr-tag-9')).toBeNull() // not "no review yet" beside it
    await waitFor(() => expect(q.inboxCalls.length).toBe(lists + 1))
    fireEvent.click(label)
    const shown = await screen.findByTestId('saved-review')
    await waitFor(() => expect(shown.textContent).toContain('Request changes.'))
    // What the PR's author wrote cannot load, run or cover anything here.
    const text = shown.querySelector('.wmde-markdown')!
    expect(text.querySelector('strong')?.textContent).toBe('holds')
    expect(text.querySelectorAll('img, table, [style], [background], .fixed')).toHaveLength(0)
    expect(text.innerHTML).not.toMatch(/x\.example|javascript/)
    fireEvent.keyDown(document, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByTestId('saved-review')).toBeNull())
  })

  it('still shows a queued PR that left the list, and what did not fit', async () => {
    const q = stubQueue([item(88, 'ready', { session: 'demo-pr88' })])
    render(<PrsTab sessionName="demo" onOpenSession={vi.fn()} />)
    const left = await screen.findByTestId('prs-queue-leftovers')
    expect(left.textContent).toContain('#88 PR 88')
    expect(screen.getByTestId('pr-queue-done-88')).toBeTruthy()
    q.problem = 'Not queued: #7.'
    fireEvent.click(screen.getByTestId('pr-tick-7'))
    fireEvent.click(screen.getByTestId('prs-queue'))
    expect(await screen.findByText('Not queued: #7.')).toBeTruthy()
    expect(screen.getByTestId('prs-queue').textContent).toBe('Review 1') // still ticked
  })

  it('counts on its button only ticked PRs the queue has not taken yet', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const q = stubQueue([item(12, 'first_pass')]) // moving, so the tab asks again
      render(<PrsTab sessionName="demo" />)
      fireEvent.click(await screen.findByTestId('pr-tick-7'))
      fireEvent.click(screen.getByTestId('pr-tick-9'))
      expect(screen.getByTestId('prs-queue').textContent).toBe('Review 2')
      q.items = [item(12, 'first_pass'), item(7, 'queued')] // taken meanwhile, elsewhere
      await vi.advanceTimersByTimeAsync(5100)
      await waitFor(() => expect(screen.getByTestId('pr-queue-state-7')).toBeTruthy())
      expect(screen.getByTestId('prs-queue').textContent).toBe('Review 1')
    } finally {
      vi.useRealTimers()
    }
  })

  it('polls only while something is moving, and only the queue', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const q = stubQueue([item(7, 'opinion', { session: 'demo-pr7' })])
      render(<PrsTab sessionName="demo" />)
      await screen.findByTestId('pr-queue-state-7')
      const lists = q.inboxCalls.length
      expect(q.asked).toBe(1)
      await vi.advanceTimersByTimeAsync(5100)
      expect(q.asked).toBe(2)
      q.items = [item(7, 'ready', { session: 'demo-pr7' })]
      await vi.advanceTimersByTimeAsync(5000)
      expect(screen.getByTestId('pr-queue-state-7').textContent).toBe('ready for you')
      const asked = q.asked
      await vi.advanceTimersByTimeAsync(60_000)
      expect(q.asked).toBe(asked)
      expect(q.inboxCalls.length).toBe(lists) // never gh's list
    } finally {
      vi.useRealTimers()
    }
  })
})
