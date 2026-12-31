/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import SessionTable from './SessionTable'
import type { Session } from './SessionCard'

afterEach(cleanup)

const s = (name: string, over: Partial<Session> = {}): Session =>
  ({
    name,
    alive: true,
    displayName: null,
    workdir: `/home/u/projects/${name}`,
    description: null,
    attached: false,
    windows: 1,
    idleState: 'idle',
    kind: null,
    ...over,
  }) as Session

function renderTable(alive: Session[], dead: Session[] = []) {
  const handlers = {
    onDelete: vi.fn(),
    onUpdate: vi.fn(),
    onReset: vi.fn(),
    babysatSessions: new Set<string>(),
    onToggleBabysit: vi.fn(),
  }
  render(
    <MemoryRouter>
      <SessionTable alive={alive} dead={dead} {...handlers} />
    </MemoryRouter>
  )
  return handlers
}

describe('SessionTable (desktop details view)', () => {
  it('shows one row per session with what it worked on, grouped by kind', () => {
    renderTable(
      [s('api', { status: 'Fixed the login redirect and added tests' }), s('notes-journal')],
      [s('old', { alive: false })]
    )
    const api = screen.getByTestId('session-row-api')
    expect(within(api).getByText('Fixed the login redirect and added tests')).toBeTruthy()
    expect(within(api).getByText('~/projects/api')).toBeTruthy()
    expect(screen.getByText('Journal')).toBeTruthy()
    expect(screen.getByText('Inactive')).toBeTruthy()
  })

  it("shows Claude's last reply as what the session worked on, with its age", () => {
    const at = new Date(Date.now() - 5 * 60_000).toISOString()
    renderTable([
      s('api', {
        lastReply: 'Renamed the skill and ran the tests',
        lastReplyAt: at,
        status: 'old',
      }),
      s('quiet'),
    ])
    const api = screen.getByTestId('session-row-api')
    expect(within(api).getByText('Renamed the skill and ran the tests')).toBeTruthy()
    expect(within(api).getByText('5m ago')).toBeTruthy()
    expect(
      within(screen.getByTestId('session-row-quiet')).getByTestId('worked-on').textContent
    ).toBe('—')
  })

  it('keeps every card action on the row', () => {
    const h = renderTable([s('api')])
    const row = screen.getByTestId('session-row-api')
    for (const title of [
      'Pause session',
      'Edit session',
      'Reset session',
      'Delete session',
      'Star session',
    ])
      expect(within(row).getByTitle(title)).toBeTruthy()
    fireEvent.click(within(row).getByTitle('Star session'))
    expect(h.onUpdate).toHaveBeenCalledWith('api', { theOne: true })
  })

  it('sorts by a column when its header is clicked', () => {
    renderTable([s('zeta', { idleState: 'blocked' }), s('alpha', { idleState: 'working' })])
    fireEvent.click(screen.getByText('Session'))
    const order = screen.getAllByTestId(/session-row-/).map((r) => r.dataset.testid)
    expect(order).toEqual(['session-row-alpha', 'session-row-zeta'])
  })
})

describe('SessionTable branch column', () => {
  it('shows the branch and uncommitted changes, or clean', () => {
    renderTable([
      s('lumbergh', {
        git: { branch: 'my-local-changes', detached: null, files: 1, insertions: 2, deletions: 6 },
      }),
      s('kricanovo', {
        git: { branch: 'main', detached: null, files: 0, insertions: 0, deletions: 0 },
      }),
      s('odd', {
        git: { branch: null, detached: '1c7e747', files: 0, insertions: 0, deletions: 0 },
      }),
    ])
    const lb = screen.getByTestId('session-row-lumbergh')
    expect(within(lb).getByText('my-local-changes')).toBeTruthy()
    expect(within(lb).getByTestId('git-changes').textContent).toMatch(/\+2 −6 · 1 file$/)
    expect(within(screen.getByTestId('session-row-kricanovo')).getByText('clean')).toBeTruthy()
    expect(
      within(screen.getByTestId('session-row-odd')).getByText('detached @1c7e747')
    ).toBeTruthy()
  })
})

describe('SessionTable scheduled work', () => {
  it('shows a clock on a session with scheduled work', () => {
    renderTable([s('soak', { scheduled: ['recurring check-in (7 * * * *): check'] }), s('api')])
    expect(screen.getByTestId('scheduled-clock').getAttribute('title')).toContain('check')
    expect(screen.getAllByTestId('scheduled-clock')).toHaveLength(1)
  })
})

describe('SessionTable update marker', () => {
  it('marks a session whose Claude Code has an update waiting for a restart', () => {
    renderTable([s('demo', { updatePending: true }), s('api')])
    expect(screen.getAllByTestId('update-pending')).toHaveLength(1)
  })
})

describe('SessionTable runs-on label (QUA-342)', () => {
  it('puts what each session runs on under its name, model only where known', () => {
    renderTable([
      s('api', { agent: 'claude-code', model: 'claude-sonnet-5-6' }),
      s('docs', { agent: 'gemini-cli', model: null }),
      s('orphan', { agent: null }),
    ])
    expect(
      within(screen.getByTestId('session-row-api')).getByText('· Claude Code · Sonnet 5.6')
    ).toBeTruthy()
    expect(within(screen.getByTestId('session-row-docs')).getByText('· Gemini CLI')).toBeTruthy()
    expect(within(screen.getByTestId('session-row-orphan')).queryByText(/·/)).toBeNull()
  })
})
