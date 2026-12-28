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

const READY = {
  state: 'ready',
  reviewer: 'claude',
  path: '/c/reviews/api/x.md',
  review: '## Verdict\n**fix first**',
  error: null,
  cost_usd: 0.2,
  duration_s: 42,
  files: ['a.py'],
}

const RUNNING_LOOP = {
  key: 'api',
  session: 'api',
  max_rounds: 3,
  cost_limit: 2,
  state: 'running',
  reason: null,
  cost: 0.2,
  rounds: [
    {
      round: 1,
      verdict: 'fix first',
      cost: 0.2,
      findings: [{ id: 'R1', severity: 'should', title: 'x' }],
      path: '/c/r1.md',
    },
  ],
}

function stub(job: object | null, loop: object | null) {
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
          job,
          loop,
          sessions: [
            { name: 'api', alive: true },
            { name: 'kricanovo', alive: true },
          ],
          lastReviewed: null,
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

describe('Review loop option', () => {
  it('starts a loop with the rounds and cost limit the user set', async () => {
    const calls = stub(null, null)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    fireEvent.click(await screen.findByTestId('review-loop'))
    fireEvent.change(screen.getByLabelText('Rounds'), { target: { value: '3' } })
    fireEvent.change(screen.getByLabelText('Cost limit'), { target: { value: '1.5' } })
    fireEvent.click(screen.getByTestId('review-start'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/review/loop'))).toBe(true))
    const post = calls.find((c) => c.url.endsWith('/review/loop'))!
    expect(post.url).toContain('/sessions/api/review/loop')
    expect(post.body).toMatchObject({ max_rounds: 3, cost_limit: 1.5, scope: 'last_n' })
  })

  it('is off by default: a plain review is started', async () => {
    const calls = stub(null, null)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    fireEvent.click(await screen.findByTestId('review-start'))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/review'))).toBe(true)
    )
    expect(calls.some((c) => c.url.includes('/loop'))).toBe(false)
  })

  it('needs a session to do the fixing when the target is a folder', async () => {
    const calls = stub(null, null)
    render(<ReviewChangesButton folder="/home/u/projects/x-dev" />)
    fireEvent.click(await screen.findByText('Review changes'))
    fireEvent.click(await screen.findByTestId('review-loop'))
    expect((screen.getByTestId('review-start') as HTMLButtonElement).disabled).toBe(true)
    fireEvent.change(await screen.findByLabelText('Session that fixes'), {
      target: { value: 'api' },
    })
    fireEvent.click(screen.getByTestId('review-start'))
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/review/folder/loop'))).toBe(true))
    const post = calls.find((c) => c.url.endsWith('/review/folder/loop'))!
    expect(post.body).toMatchObject({ path: '/home/u/projects/x-dev', session: 'api' })
  })
})

describe('A running review loop', () => {
  it('shows its round, opens its trail and can be stopped', async () => {
    const calls = stub({ ...READY, state: 'sent' }, RUNNING_LOOP)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText(/Loop: round 1 of 3/))
    const panel = await screen.findByTestId('review-loop-panel')
    expect(panel.textContent).toContain('fix first')
    expect(panel.textContent).toContain('$0.20 of $2.00')
    fireEvent.click(screen.getByText('Stop loop'))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/review/loop/stop'))).toBe(
        true
      )
    )
  })

  it('says on the row and in the panel when it waits for the session to be idle', async () => {
    stub({ ...READY, state: 'ready' }, { ...RUNNING_LOOP, waiting: 'the session to be idle' })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Loop: round 1 of 3, waiting for idle…'))
    const note = await screen.findByTestId('review-loop-waiting')
    expect(note.textContent).toContain('Now waiting for the session to be idle.')
    expect(note.textContent).toContain('a chat in it holds the loop')
  })

  it('shows each round as confirmed, withdrawn and disputed, with what is disputed', async () => {
    stub(READY, {
      ...RUNNING_LOOP,
      state: 'done',
      reason: 'the session rejected every finding; 1 disputed finding needs you',
      rounds: [
        {
          round: 1,
          verdict: 'fix first',
          cost: 0.3,
          findings: [
            { id: 'R1', severity: 'should', title: 'x' },
            { id: 'R2', severity: 'nit', title: 'y' },
          ],
          answers: [
            { id: 'R1', verdict: 'wrong', evidence: 'line 4 covers it' },
            { id: 'R2', verdict: 'wrong', evidence: 'named so on purpose' },
          ],
          outcomes: {
            R1: { state: 'disputed', why: 'b.py:9 calls it with None' },
            R2: { state: 'withdrawn', why: 'fair' },
          },
          reply_cost: 0.06,
          path: '/c/r1.md',
        },
      ],
    })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review ready'))
    const summary = await screen.findByTestId('review-loop-summary')
    expect(summary.textContent).toContain(
      'Round 1: fix first, 2 findings · confirmed 0 · withdrawn 1 · disputed 1 · reply ~$0.06'
    )
    expect(screen.getByTestId('review-loop-disputed').textContent).toBe(
      'R1 disputed, needs you - session: line 4 covers it · reviewer: b.py:9 calls it with None'
    )
  })

  it('says why a finished loop ended, above the last review', async () => {
    stub(READY, {
      ...RUNNING_LOOP,
      state: 'done',
      reason: 'reached 3 rounds; the last review findings are still open',
    })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review ready'))
    const summary = await screen.findByTestId('review-loop-summary')
    expect(summary.textContent).toContain('reached 3 rounds')
  })
})

describe('After a folder loop', () => {
  it("preselects the loop's fixing session for a manual send", async () => {
    stub(READY, {
      ...RUNNING_LOOP,
      session: 'kricanovo',
      state: 'done',
      reason: 'reviewer says ship after 1 round',
    })
    render(<ReviewChangesButton folder="/home/u/projects/x-dev" />)
    fireEvent.click(await screen.findByText('Review ready'))
    const picker = (await screen.findByLabelText(
      'Session to send the review to'
    )) as HTMLSelectElement
    expect(picker.value).toBe('kricanovo')
  })
})
