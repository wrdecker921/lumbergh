/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import SessionCard, { type Session } from './SessionCard'

afterEach(cleanup)

const session = (over: Partial<Session> = {}): Session =>
  ({
    name: 'kricanovo',
    alive: true,
    displayName: null,
    workdir: '/home/u/projects/kricanovo',
    description: null,
    attached: false,
    windows: 1,
    idleState: 'idle',
    ...over,
  }) as Session

function renderCard(s: Session) {
  render(
    <MemoryRouter>
      <SessionCard session={s} onDelete={vi.fn()} onUpdate={vi.fn()} onReset={vi.fn()} />
    </MemoryRouter>
  )
}

describe('SessionCard scheduled clock', () => {
  it('shows the clock, with the check-in time, on a card with scheduled work', () => {
    renderCard(session({ scheduled: ['check-in at 9:44 PM today: say hello'] }))
    expect(screen.getByTestId('scheduled-clock').getAttribute('title')).toContain('9:44 PM today')
  })

  it('shows no clock without scheduled work', () => {
    renderCard(session({ scheduled: [] }))
    expect(screen.queryByTestId('scheduled-clock')).toBeNull()
  })
})

describe('SessionCard update marker', () => {
  it('marks a card whose Claude Code has an update waiting for a restart', () => {
    renderCard(session({ updatePending: true }))
    expect(screen.getByTestId('update-pending').getAttribute('title')).toContain('restart')
  })
})
