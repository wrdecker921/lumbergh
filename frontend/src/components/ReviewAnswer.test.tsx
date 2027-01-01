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

const LOOP = {
  session: 'api',
  max_rounds: 3,
  cost_limit: 2,
  state: 'done',
  reason: 'reached 3 rounds; the last review findings are still open',
  cost: 0.6,
  rounds: [],
  asks: 'review loop stopped in round 3 of 3: reached 3 rounds. 1 open: drops the last row',
  parked: false,
  open: [{ id: 'R1', severity: 'blocker', text: 'drops the last row' }],
  diff: '/session/api?tab=git&focus=panel&compare=aaaaaaa..bbbbbbb',
}
const JOB = { state: 'ready', review: '## Verdict\n**fix first**', files: [], path: '/r.md' }

function stub(loop: object, job: object | null = JOB, refuse?: string) {
  const sent: { url: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        sent.push({ url: String(url), body: JSON.parse(String(init.body)) })
        if (refuse)
          return { ok: false, status: 409, json: async () => ({ detail: { error: refuse } }) }
      }
      return { ok: true, json: async () => ({ job, loop }) }
    })
  )
  return sent
}

describe('A review loop that waits for you', () => {
  it('says so on the row, and shows the open finding and the diff', async () => {
    stub(LOOP)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review needs you'))
    expect(screen.getByTestId('loop-answer-open').textContent).toContain('drops the last row')
    expect(screen.getByText('Open the diff').getAttribute('href')).toBe(LOOP.diff)
  })

  it('sends go with the note', async () => {
    const sent = stub(LOOP)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review needs you'))
    fireEvent.change(screen.getByLabelText('Note with your answer'), {
      target: { value: 'keep the old name' },
    })
    fireEvent.click(screen.getByText('Go'))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0].url).toContain('/sessions/api/answer')
    expect(sent[0].body).toEqual({ answer: 'go', note: 'keep the old name' })
    await waitFor(() => expect(screen.queryByTestId('loop-answer')).toBeNull())
  })

  it('asks for the new cost cap when the change is out of money', async () => {
    const sent = stub({ ...LOOP, needs_cap: 2.31, prior_rounds: 2, prior_cost: 1.5 })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review needs you'))
    expect((screen.getByLabelText('New cost cap') as HTMLInputElement).value).toBe('3')
    expect(screen.getByTestId('review-loop-summary').textContent).toContain('$2.10 of $2.00')
    fireEvent.change(screen.getByLabelText('New cost cap'), { target: { value: '4' } })
    fireEvent.click(screen.getByText('Go'))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0].body).toEqual({ answer: 'go', note: null, cap: 4 })
  })

  it('suggests no cap above the most there is, $20', async () => {
    const sent = stub({ ...LOOP, needs_cap: 19.31 })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review needs you'))
    expect((screen.getByLabelText('New cost cap') as HTMLInputElement).value).toBe('20')
    fireEvent.click(screen.getByText('Go'))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0].body).toEqual({ answer: 'go', note: null, cap: 20 })
  })

  it('offers no go when another review needs more than $20', async () => {
    stub({ ...LOOP, needs_cap: 20.4 })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review needs you'))
    expect(screen.queryByLabelText('New cost cap')).toBeNull()
    expect((screen.getByText('Go') as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByTestId('loop-answer').textContent).toContain('more than the $20')
  })

  it('offers no raise of the cap, and no go, once it was raised', async () => {
    stub({ ...LOOP, needs_cap: 2.31, cap_used: true, uncounted: 1 })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review needs you'))
    expect(screen.queryByLabelText('New cost cap')).toBeNull()
    expect((screen.getByText('Go') as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByTestId('loop-answer').textContent).toContain('raised once already')
    expect(screen.getByTestId('review-loop-summary').textContent).toContain('1 cut off at unknown')
  })

  it('needs a note for a pivot', async () => {
    stub(LOOP)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review needs you'))
    const pivot = screen.getByText('Pivot') as HTMLButtonElement
    expect(pivot.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Note with your answer'), { target: { value: 'x' } })
    expect(pivot.disabled).toBe(false)
  })

  it('keeps the note and says why when the answer was refused', async () => {
    stub(LOOP, JOB, 'not recorded: api is working')
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review needs you'))
    fireEvent.click(screen.getByText('Stop'))
    expect((await screen.findByRole('alert')).textContent).toContain('api is working')
    expect(screen.getByTestId('loop-answer')).toBeTruthy()
  })

  it('can be answered when the loop ended before any review ran', async () => {
    stub({ ...LOOP, open: [] }, null)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review needs you'))
    expect(screen.getByText('Go')).toBeTruthy()
  })

  it('offers go and pivot, not stop, once you stopped it', async () => {
    stub({ ...LOOP, asks: null, parked: true })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review ready'))
    expect(screen.getByText('Go')).toBeTruthy()
    expect(screen.queryByText('Stop')).toBeNull()
  })
})
