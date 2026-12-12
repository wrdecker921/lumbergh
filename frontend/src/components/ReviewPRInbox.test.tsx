/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent } from '@testing-library/react'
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

describe('The Review dialog is for your own changes', () => {
  it('points at the PRs tab instead of listing pull requests', async () => {
    const calls = stub({
      available: true,
      waiting: [row(7, 'Teammate change')],
      reviewed: [],
      other: [],
    })
    render(<ReviewChangesButton sessionName="pulse" />)
    fireEvent.click(await screen.findByText('Review changes'))
    expect((await screen.findByTestId('prs-pointer')).textContent).toContain('PRs tab')
    expect(screen.queryByTestId('pr-inbox')).toBeNull()
    expect(screen.queryByTestId('pr-review-7')).toBeNull()
    expect(calls.some((c) => c.url.endsWith('/prs'))).toBe(false) // not even fetched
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
    expect(await screen.findByTestId('review-note-dialog')).toBeTruthy()
    expect(calls.some((c) => c.url.endsWith('/prs/36/review'))).toBe(false)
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
