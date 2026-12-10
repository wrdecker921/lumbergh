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

const WT = '/home/u/projects/krica-wt/stretch'

const READY = {
  state: 'ready',
  reviewer: 'claude',
  path: '/c/reviews/krica/x.md',
  review: '## Verdict\n**fix first**',
  error: null,
  cost_usd: 0.1,
  duration_s: 40,
  files: ['a.py'],
  owner: 'krica',
  folder: WT,
}

function stub(status: Record<string, unknown>) {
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
          worktrees: [{ path: WT, branch: 'chore/stretch' }],
          sessions: [{ name: 'krica', alive: true }],
          lastReviewed: null,
          checks: [],
          recentCommits: [
            { sha: 'aaa', short: 'aaa', subject: 'newest' },
            { sha: 'bbb', short: 'bbb', subject: 'older' },
          ],
          ...status,
        }),
      }
    })
  )
  return calls
}

describe("Reviewing a session's worktree from its row", () => {
  it('offers the worktree and reviews it as a folder owned by the session', async () => {
    const calls = stub({})
    render(<ReviewChangesButton sessionName="krica" />)
    fireEvent.click(await screen.findByText('Review changes'))
    const where = (await screen.findByLabelText('What to review')) as HTMLSelectElement
    expect(where.textContent).toContain('krica-wt/stretch (chore/stretch)')
    fireEvent.change(where, { target: { value: WT } })
    // A worktree defaults to its branch's own commits (since it left the main branch).
    expect(await screen.findByText("The branch's own commits")).toBeTruthy()
    fireEvent.click(await screen.findByTestId('review-start'))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/review/folder'))).toBe(true)
    )
    const post = calls.find((c) => c.method === 'POST' && c.url.endsWith('/review/folder'))!
    expect(post.body).toMatchObject({ path: WT, owner: 'krica', scope: 'auto' })
    expect(screen.queryByText("The branch's own commits")).toBeNull() // dialog closed
  })

  it('loops on the worktree with this session as the fixer, without asking which', async () => {
    const calls = stub({})
    render(<ReviewChangesButton sessionName="krica" />)
    fireEvent.click(await screen.findByText('Review changes'))
    fireEvent.change(await screen.findByLabelText('What to review'), { target: { value: WT } })
    fireEvent.click(await screen.findByTestId('review-loop'))
    expect(screen.queryByLabelText('Session that fixes')).toBeNull()
    fireEvent.click(screen.getByTestId('review-start'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/review/folder/loop'))).toBe(true))
    const post = calls.find((c) => c.url.endsWith('/review/folder/loop'))!
    expect(post.body).toMatchObject({ path: WT, session: 'krica' })
  })

  it('shows no choice when the repo has no other worktrees', async () => {
    stub({ worktrees: [] })
    render(<ReviewChangesButton sessionName="krica" />)
    fireEvent.click(await screen.findByText('Review changes'))
    await screen.findByTestId('review-start')
    expect(screen.queryByLabelText('What to review')).toBeNull()
  })

  it("shows the worktree's finished review on the row and sends it back to the session", async () => {
    const calls = stub({ job: READY, folder: WT })
    render(<ReviewChangesButton sessionName="krica" />)
    fireEvent.click(await screen.findByText('Review ready'))
    expect((await screen.findByTestId('review-panel')).textContent).toContain('fix first')
    fireEvent.click(screen.getByTestId('review-send'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/review/folder/send'))).toBe(true))
    const post = calls.find((c) => c.url.endsWith('/review/folder/send'))!
    expect(post.body).toMatchObject({ path: WT, session: 'krica' })
  })
})

describe('Start fresh on a pull request send', () => {
  const PR_READY = { ...READY, pr: 4705, pr_url: 'https://github.com/o/r/pull/4705' }
  afterEach(() => {
    try {
      localStorage.clear()
    } catch {
      // storage can be unavailable; nothing to clear then
    }
  })

  it('is offered for a pull request, off at first, and sent when ticked', async () => {
    const calls = stub({ job: PR_READY, folder: WT })
    render(<ReviewChangesButton sessionName="krica" />)
    fireEvent.click(await screen.findByText('Review ready'))
    const box = (await screen.findByTestId('review-fresh')) as HTMLInputElement
    expect(box.checked).toBe(false)
    fireEvent.click(box)
    fireEvent.click(screen.getByTestId('review-send'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/review/folder/send'))).toBe(true))
    const post = calls.find((c) => c.url.endsWith('/review/folder/send'))!
    expect(post.body).toMatchObject({ path: WT, session: 'krica', fresh: true })
  })

  it('remembers the last choice for the next pull request', async () => {
    stub({ job: PR_READY, folder: WT })
    const first = render(<ReviewChangesButton sessionName="krica" />)
    fireEvent.click(await screen.findByText('Review ready'))
    fireEvent.click(await screen.findByTestId('review-fresh'))
    first.unmount()
    render(<ReviewChangesButton sessionName="krica" />)
    fireEvent.click(await screen.findByText('Review ready'))
    expect(((await screen.findByTestId('review-fresh')) as HTMLInputElement).checked).toBe(true)
  })

  it('is never offered for a review of the session’s own work', async () => {
    const calls = stub({ job: READY, folder: WT })
    render(<ReviewChangesButton sessionName="krica" />)
    fireEvent.click(await screen.findByText('Review ready'))
    await screen.findByTestId('review-send')
    expect(screen.queryByTestId('review-fresh')).toBeNull()
    fireEvent.click(screen.getByTestId('review-send'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/review/folder/send'))).toBe(true))
    const post = calls.find((c) => c.url.endsWith('/review/folder/send'))!
    expect(post.body?.fresh).toBeFalsy()
  })
})
