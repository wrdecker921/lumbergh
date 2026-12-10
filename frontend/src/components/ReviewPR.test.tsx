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

const PR = {
  number: 34,
  title: 'Swap the width argument',
  url: 'https://github.com/x/y/pull/34',
  base: 'main',
  base_sha: 'base0000',
}

function stub(pr: object | null, lastReviewed: string | null = null) {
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
      return {
        ok: true,
        json: async () => ({
          job: null,
          loop: null,
          folder: null,
          worktrees: [],
          pr,
          lastReviewed,
          checks: [],
          recentCommits: [
            { sha: 'aaa', short: 'aaa', subject: 'newest' },
            { sha: 'bbb', short: 'bbb', subject: 'older' },
          ],
        }),
      }
    })
  )
  return calls
}

describe('Review by pull request', () => {
  it('names the PR and reviews its own commits by default, even after an earlier review', async () => {
    const calls = stub(PR, 'old0000')
    render(<ReviewChangesButton sessionName="krica" />)
    fireEvent.click(await screen.findByText('Review changes'))
    expect(await screen.findByText(/PR #34: Swap the width argument/)).toBeTruthy()
    fireEvent.click(screen.getByTestId('review-start'))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/review'))).toBe(true)
    )
    const post = calls.find((c) => c.method === 'POST' && c.url.endsWith('/review'))!
    expect(post.body).toMatchObject({ scope: 'since', commit: 'base0000' })
  })

  it('offers no PR choice when the branch has no open PR', async () => {
    stub(null)
    render(<ReviewChangesButton sessionName="krica" />)
    fireEvent.click(await screen.findByText('Review changes'))
    await screen.findByTestId('review-start')
    expect(screen.queryByText(/PR #/)).toBeNull()
  })
})
