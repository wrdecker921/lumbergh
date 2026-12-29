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
  review: '## Verdict\n**ship**, looks right.',
  error: null,
  cost_usd: 0.12,
  duration_s: 42,
  files: ['a.py'],
}

function stub(initial: object | null) {
  const calls: { url: string; method: string; body: unknown }[] = []
  let job = initial
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({
        url: String(url),
        method,
        body: init?.body ? JSON.parse(String(init.body)) : null,
      })
      if (method === 'POST' && String(url).endsWith('/review')) job = { ...READY, state: 'running' }
      if (String(url).endsWith('/send')) job = { ...READY, state: 'sent' }
      return {
        ok: true,
        json: async () => ({
          job,
          lastReviewed: null,
          checks: ['pytest (.)', 'validate decks'],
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

describe('ReviewChangesButton', () => {
  it('asks for a scope and an optional note, then starts one review', async () => {
    const calls = stub(null)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    // No review before: "last N commits" is preselected and "since last review" absent.
    await screen.findByLabelText('Number of commits')
    expect(screen.queryByText('Since the last review')).toBeNull()
    expect(screen.getByTestId('review-checks-list').textContent).toBe(
      'Will run: pytest (.) · validate decks'
    )
    fireEvent.change(screen.getByLabelText('Number of commits'), { target: { value: '3' } })
    fireEvent.change(screen.getByPlaceholderText(/Optional/), { target: { value: 'edge case' } })
    fireEvent.click(screen.getByTestId('review-start'))
    await waitFor(() => expect(screen.getByText('Reviewing…')).toBeTruthy())
    const posts = calls.filter((c) => c.method === 'POST')
    expect(posts).toEqual([
      {
        url: expect.stringMatching(/\/sessions\/api\/review$/),
        method: 'POST',
        body: { note: 'edge case', run_checks: true, uncommitted: true, scope: 'last_n', n: 3 },
      },
    ])
  })

  it('opens a finished review and sends it back to the session', async () => {
    const calls = stub(READY)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review ready'))
    expect(await screen.findByTestId('review-panel')).toBeTruthy()
    expect(screen.getByText(/42s · ~\$0.12 · 1 file/)).toBeTruthy()
    fireEvent.click(screen.getByTestId('review-send'))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/review/send'))).toBe(true)
    )
  })

  it('says why a send was refused, outside the scrolling review', async () => {
    const why = 'api is still waiting on your answer. Reply there, then send again.'
    stub(READY)
    const answer = globalThis.fetch
    vi.stubGlobal('fetch', (url: string, init?: RequestInit) =>
      String(url).endsWith('/send')
        ? Promise.resolve({ ok: false, status: 409, json: async () => ({ detail: why }) })
        : answer(url, init)
    )
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review ready'))
    fireEvent.click(await screen.findByTestId('review-send'))
    const shown = await screen.findByRole('alert')
    expect(shown.textContent).toBe(why)
    expect(screen.getByTestId('review-panel').contains(shown)).toBe(false)
  })
})

describe('ReviewChangesButton scope', () => {
  it('can review since a picked commit', async () => {
    const calls = stub(null)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'bbb' } })
    fireEvent.click(screen.getAllByRole('radio')[1])
    fireEvent.click(screen.getByTestId('review-start'))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'POST').map((c) => c.body)).toEqual([
        { note: null, run_checks: true, uncommitted: true, scope: 'since', commit: 'bbb' },
      ])
    )
  })
})

describe('ReviewChangesButton with a commit open', () => {
  it('preselects reviewing from that commit onward', async () => {
    const calls = stub(null)
    render(
      <ReviewChangesButton
        sessionName="api"
        selected={{ rev: 'abc~1', label: 'From abc onward (this commit)' }}
      />
    )
    fireEvent.click(await screen.findByText('Review changes'))
    expect(await screen.findByText('From abc onward (this commit)')).toBeTruthy()
    await screen.findByRole('combobox')
    fireEvent.click(screen.getByTestId('review-run-checks')) // a quick read-only review
    fireEvent.click(screen.getByTestId('review-start'))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'POST').map((c) => c.body)).toEqual([
        { note: null, run_checks: false, uncommitted: true, scope: 'since', commit: 'abc~1' },
      ])
    )
  })
})

describe('ReviewChangesButton after the session answered', () => {
  it("shows the session's verdict on each finding", async () => {
    stub({
      ...READY,
      state: 'answered',
      answers: [
        { id: 'R1', verdict: 'confirmed', evidence: 'store.py:12' },
        { id: 'R2', verdict: 'wrong', evidence: 'covered by test_x' },
      ],
      feedback: 'R2 missed a test',
    })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review answered'))
    const box = await screen.findByTestId('review-answers')
    expect(box.textContent).toContain('R1 confirmed - store.py:12')
    expect(box.textContent).toContain('Feedback on the review: R2 missed a test')
    expect(screen.queryByTestId('review-send')).toBeNull()
  })

  it('says which mode the hand-back was sent in', async () => {
    stub({ ...READY, state: 'answered', answers: [], sent_mode: 'Mode: loop, round 1 of 2' })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review answered'))
    expect((await screen.findByTestId('review-sent-mode')).textContent).toContain(
      'Mode: loop, round 1 of 2'
    )
  })
})

describe('ReviewChangesButton start dialog', () => {
  it('takes a whole number of commits and survives a preview it cannot read', async () => {
    // "2.5" sent n=2.5; the 422's list-shaped detail was rendered as text and the page fell over.
    const calls = stub(null)
    const real = globalThis.fetch
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const r = await real(url, init)
        if (String(url).includes('/preview?'))
          return { ok: false, json: async () => ({ detail: [{ msg: 'not an integer' }] }) }
        return r
      })
    )
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    const box = await screen.findByLabelText('Number of commits')
    fireEvent.change(box, { target: { value: '2.5' } })
    await waitFor(() => expect(calls.some((c) => c.url.includes('/preview?'))).toBe(true), {
      timeout: 2000,
    })
    await new Promise((r) => setTimeout(r, 50)) // the refused preview has been read
    expect(screen.queryByTestId('review-counts')).toBeNull()
    fireEvent.click(screen.getByTestId('review-start'))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'POST').map((c) => c.body)).toEqual([
        { note: null, run_checks: true, uncommitted: true, scope: 'last_n', n: 3 },
      ])
    )
  })

  it('offers since-main on a long-lived branch but does not pick it', async () => {
    stub(null)
    const real = globalThis.fetch
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const d = await (await real(url, init)).json()
        const mainBase = { sha: 'm1', short: 'm1', branch: 'main', commits: 437, preselect: false }
        return { ok: true, json: async () => ({ ...d, mainBase }) }
      })
    )
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    const main = await screen.findByLabelText(/since this branch left main \(m1\): 437 commits/)
    expect((main as HTMLInputElement).checked).toBe(false)
  })

  it('starts from where the branch left main and says how much that covers', async () => {
    const calls = stub(null)
    const real = globalThis.fetch
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const r = await real(url, init)
        const d = await r.json()
        if (String(url).includes('/preview?'))
          return { ok: true, json: async () => ({ base: 'm1', commits: 9, files: 52 }) }
        return {
          ok: true,
          json: async () => ({
            ...d,
            mainBase: { sha: 'm1', short: 'm1', branch: 'main', commits: 9, preselect: true },
          }),
        }
      })
    )
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    expect((await screen.findByTestId('review-counts')).textContent).toBe(
      'This review covers 9 commits and 52 files.'
    )
    const main = screen.getByLabelText(/since this branch left main \(m1\): 9 commits/)
    expect((main as HTMLInputElement).checked).toBe(true)
    const preview = calls.find((c) => c.url.includes('/preview?'))
    expect(preview?.url).toContain('scope=since&commit=m1')
    fireEvent.click(screen.getByTestId('review-start'))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'POST').map((c) => c.body)).toEqual([
        { note: null, run_checks: true, uncommitted: true, scope: 'since', commit: 'm1' },
      ])
    )
  })

  it("says a repo's own gate is not run", async () => {
    stub(null)
    const real = globalThis.fetch
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const r = await real(url, init)
        const d = await r.json()
        return { ok: true, json: async () => ({ ...d, checks: [], gate: 'pre-commit' }) }
      })
    )
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    const list = await screen.findByTestId('review-checks-list')
    expect(list.textContent).toContain("This repo's gate is pre-commit")
    expect(list.textContent).not.toContain('No tests or checks found')
  })

  it('says plainly whether it starts a loop or a single review', async () => {
    stub(null)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    await screen.findByLabelText('Number of commits')
    expect(screen.getByTestId('review-start-mode').textContent).toContain(
      'Mode: single review, ask first'
    )
    fireEvent.click(screen.getByTestId('review-loop'))
    expect(screen.getByTestId('review-start-mode').textContent).toContain('Mode: loop, 2 rounds')
  })
})

describe('ReviewChangesButton committed only', () => {
  it('can leave uncommitted changes out', async () => {
    const calls = stub(null)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    await screen.findByLabelText('Number of commits')
    fireEvent.click(screen.getByTestId('review-include-wip'))
    fireEvent.click(screen.getByTestId('review-start'))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'POST').map((c) => c.body)).toEqual([
        { note: null, run_checks: true, uncommitted: false, scope: 'last_n', n: 5 },
      ])
    )
  })
})

describe('ReviewChangesButton for a folder', () => {
  it('starts a folder review and sends it only to a chosen session', async () => {
    const calls: { url: string; body: unknown }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const u = String(url)
        if (init?.body) calls.push({ url: u, body: JSON.parse(String(init.body)) })
        if (u.endsWith('/sessions'))
          return { ok: true, json: async () => ({ sessions: [{ name: 'lumbergh', alive: true }] }) }
        return { ok: true, json: async () => ({ job: READY, checks: [], recentCommits: [] }) }
      })
    )
    render(<ReviewChangesButton folder="/home/u/projects/lumbergh-dev" />)
    fireEvent.click(await screen.findByText('Review ready'))
    const send = await screen.findByTestId('review-send')
    expect((send as HTMLButtonElement).disabled).toBe(true) // no session chosen yet
    fireEvent.change(await screen.findByLabelText('Session to send the review to'), {
      target: { value: 'lumbergh' },
    })
    fireEvent.click(send)
    await waitFor(() =>
      expect(calls).toEqual([
        {
          url: expect.stringMatching(/\/review\/folder\/send$/),
          body: { path: '/home/u/projects/lumbergh-dev', session: 'lumbergh' },
        },
      ])
    )
  })
})

describe('ReviewChangesButton for a big change', () => {
  it('says which files were left out and how to review them', async () => {
    stub({ ...READY, cut_files: ['frontend/src/a.tsx', 'backend/tests/test_x.py'] })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review ready'))
    const note = await screen.findByTestId('review-cut')
    expect(note.textContent).toContain('frontend/src/a.tsx, backend/tests/test_x.py')
    expect(note.textContent).toContain('e.g. frontend/ backend/')
    expect(note.textContent).toContain('Not reviewed in full')
    // Above the review, where the verdict is, not under it.
    const panel = screen.getByTestId('review-panel')
    expect(panel.firstElementChild?.getAttribute('data-testid')).toBe('review-cut')
  })

  it('does not point a pull request review at the paths box, which it has no use for', async () => {
    stub({ ...READY, pr: 12, pr_url: 'https://github.com/o/r/pull/12', cut_files: ['docs/a.md'] })
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review ready'))
    const note = await screen.findByTestId('review-cut')
    expect(note.textContent).toContain('docs/a.md')
    expect(note.textContent).not.toContain('Only these paths')
    expect(note.textContent).toContain('ask the session')
  })

  it('can limit a review to paths', async () => {
    const calls = stub(null)
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    await screen.findByLabelText('Number of commits')
    fireEvent.change(screen.getByLabelText('Only these paths'), {
      target: { value: 'frontend/, glasses/' },
    })
    fireEvent.click(screen.getByTestId('review-start'))
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'POST').map((c) => c.body)).toEqual([
        {
          note: null,
          run_checks: true,
          uncommitted: true,
          paths: ['frontend/', 'glasses/'],
          scope: 'last_n',
          n: 5,
        },
      ])
    )
  })
})

describe('ReviewChangesButton inside a row label', () => {
  it("renders its dialog outside the row's label, so clicks can't tick its checkbox", async () => {
    // A click inside a <label> activates the label's checkbox in a real browser, even
    // with propagation stopped; the Worktrees panel's "remove" checkbox flipped that way.
    stub(null)
    render(
      <label data-testid="row-label">
        <input type="checkbox" aria-label="Select /w/x" />
        <ReviewChangesButton folder="/home/u/w/x" compact />
      </label>
    )
    fireEvent.click(await screen.findByTestId('review-changes'))
    const dialog = await screen.findByTestId('review-note-dialog')
    expect(screen.getByTestId('row-label').contains(dialog)).toBe(false)
    fireEvent.click(screen.getByText(/fresh Claude/))
    expect((screen.getByLabelText('Select /w/x') as HTMLInputElement).checked).toBe(false)
  })
})

describe('ReviewChangesButton when the server is unreachable', () => {
  it('says so instead of failing silently', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        if (init?.method === 'POST') throw new TypeError('Failed to fetch')
        return { ok: true, json: async () => ({ job: null, recentCommits: [], checks: [] }) }
      })
    )
    render(<ReviewChangesButton sessionName="api" />)
    fireEvent.click(await screen.findByText('Review changes'))
    await screen.findByLabelText('Number of commits')
    fireEvent.click(screen.getByTestId('review-start'))
    expect(await screen.findByText(/could not reach Lumbergh/)).toBeTruthy()
  })
})
