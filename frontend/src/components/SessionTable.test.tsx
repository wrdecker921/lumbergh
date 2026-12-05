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
