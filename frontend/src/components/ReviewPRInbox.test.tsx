/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import ReviewChangesButton from './ReviewChanges'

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
  ...extra,
})

function stub(inbox: object) {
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
      const data = String(url).endsWith('/prs')
        ? inbox
        : {
            job: null,
            loop: null,
            folder: null,
            worktrees: [],
            pr: null,
            lastReviewed: null,
            checks: [],
            recentCommits: [
              { sha: 'aaa', short: 'aaa', subject: 'newest' },
              { sha: 'bbb', short: 'bbb', subject: 'older' },
            ],
          }
      return { ok: true, json: async () => data }
    })
  )
  return calls
}

describe('Pull requests in the Review dialog', () => {
  it('lists what waits on you first and reviews one with its tests off', async () => {
    const calls = stub({
      available: true,
      waiting: [row(7, 'Teammate change', { state: 'not reviewed yet' })],
      reviewed: [row(12, 'Needs fixes', { state: 'you requested changes' })],
      other: [
        row(10, 'Ready', { approved: true }),
        row(9, 'Another one'),
        row(8, 'A draft', { draft: true }),
      ],
    })
    render(<ReviewChangesButton sessionName="pulse" />)
    fireEvent.click(await screen.findByText('Review changes'))
    const list = await screen.findByTestId('pr-inbox')
    expect(list.textContent).toMatch(
      /Waiting on you \(1\).*#7.*Teammate change.*not reviewed yet.*You reviewed, not approved to merge yet \(1\).*#12.*you requested changes.*Other open PRs.*#10.*approved.*#9.*#8/s
    )
    expect(list.textContent).toContain('draft')
    fireEvent.click(screen.getByTestId('pr-review-7'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/prs/7/review'))).toBe(true))
    const post = calls.find((c) => c.url.endsWith('/prs/7/review'))!
    expect(post.body).toMatchObject({ run_checks: false })
  })

  it('runs the tests of my own PRs by default, and only on request for others', async () => {
    const calls = stub({
      available: true,
      waiting: [],
      reviewed: [],
      other: [row(37, 'Mine', { mine: true }), row(9, 'Theirs')],
    })
    render(<ReviewChangesButton sessionName="pulse" />)
    fireEvent.click(await screen.findByText('Review changes'))
    await screen.findByTestId('pr-inbox')
    expect(screen.getByText(/other people's PRs/)).toBeTruthy()
    fireEvent.click(screen.getByTestId('pr-review-37'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/prs/37/review'))).toBe(true))
    expect(calls.find((c) => c.url.endsWith('/prs/37/review'))!.body).toMatchObject({
      run_checks: true,
    })
  })

  it("offers no PR review for the branch the session is on: that's its own work", async () => {
    stub({
      available: true,
      waiting: [],
      reviewed: [],
      other: [row(5, 'My branch', { own: true })],
    })
    render(<ReviewChangesButton sessionName="pulse" />)
    fireEvent.click(await screen.findByText('Review changes'))
    const list = await screen.findByTestId('pr-inbox')
    expect(list.textContent).toContain('your branch')
    expect(screen.queryByTestId('pr-review-5')).toBeNull()
  })

  it('says so plainly when gh cannot list pull requests', async () => {
    stub({
      available: false,
      waiting: [],
      reviewed: [],
      other: [],
      reason: 'gh: GraphQL: Resource protected by organization SAML enforcement.',
    })
    render(<ReviewChangesButton sessionName="pulse" />)
    fireEvent.click(await screen.findByText('Review changes'))
    expect((await screen.findByTestId('pr-inbox')).textContent).toContain(
      "Can't list pull requests: gh: GraphQL: Resource protected by organization SAML"
    )
  })
})

describe('A finished review does not block the next', () => {
  const ANSWERED = {
    state: 'answered',
    reviewer: 'claude',
    path: '/c/r.md',
    review: '## Verdict\n**ship**',
    error: null,
    cost_usd: 0.1,
    duration_s: 30,
    files: ['a.py'],
    pr: 37,
    owner: 'pulse',
    folder: '/c/pr-checkouts/k-pr37',
  }

  function stubWithJob() {
    const calls: { url: string; method: string }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        calls.push({ url: String(url), method: init?.method ?? 'GET' })
        const data = String(url).endsWith('/prs')
          ? { available: true, waiting: [], reviewed: [], other: [row(36, 'Next one')] }
          : {
              job: ANSWERED,
              loop: null,
              folder: ANSWERED.folder,
              worktrees: [],
              pr: null,
              lastReviewed: null,
              checks: [],
              recentCommits: [
                { sha: 'aaa', short: 'aaa', subject: 'newest' },
                { sha: 'bbb', short: 'bbb', subject: 'older' },
              ],
            }
        return { ok: true, json: async () => data }
      })
    )
    return calls
  }

  it('offers a new review next to the finished one', async () => {
    const calls = stubWithJob()
    render(<ReviewChangesButton sessionName="pulse" />)
    expect(await screen.findByText('Review answered')).toBeTruthy()
    fireEvent.click(screen.getByTestId('review-new'))
    fireEvent.click(await screen.findByTestId('pr-review-36'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/prs/36/review'))).toBe(true))
  })

  it('has Review another inside the result window', async () => {
    stubWithJob()
    render(<ReviewChangesButton sessionName="pulse" />)
    fireEvent.click(await screen.findByText('Review answered'))
    fireEvent.click(await screen.findByText('Review another'))
    expect(await screen.findByTestId('review-note-dialog')).toBeTruthy()
  })
})

describe('A PR that moved on after its review', () => {
  it('says so in the result window', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({
          job: {
            state: 'ready',
            reviewer: 'claude',
            path: '/c/r.md',
            review: '## Verdict\n**ship**',
            error: null,
            cost_usd: 0.1,
            duration_s: 30,
            files: ['a.py'],
            pr: 36,
            owner: 'pulse',
            folder: '/c/pr-checkouts/k-pr36',
          },
          loop: null,
          folder: '/c/pr-checkouts/k-pr36',
          prMoved: { reviewed: '30d0c2f', now: '21edb2c' },
          worktrees: [],
          pr: null,
          lastReviewed: null,
          checks: [],
          recentCommits: [],
        }),
      }))
    )
    render(<ReviewChangesButton sessionName="pulse" />)
    fireEvent.click(await screen.findByText('Review ready'))
    expect(
      await screen.findByText(
        'PR has moved on since this review: reviewed 30d0c2f, head is now 21edb2c'
      )
    ).toBeTruthy()
  })
})
