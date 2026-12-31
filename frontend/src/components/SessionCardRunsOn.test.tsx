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
    name: 'web',
    alive: true,
    displayName: null,
    workdir: '/home/u/projects/web',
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

describe('SessionCard runs-on label (QUA-342)', () => {
  it('names the provider and model of a session created on the default agent', () => {
    renderCard(session({ agentProvider: null, agent: 'claude-code', model: 'claude-opus-5-5' }))
    expect(screen.getByText('Claude Code · Opus 5.5')).toBeTruthy()
  })

  it('shows the provider alone where the model is not known', () => {
    renderCard(session({ agentProvider: 'agy', agent: 'agy', model: null }))
    expect(screen.getByText('Antigravity CLI')).toBeTruthy()
  })

  it('shows an unknown provider as its raw key', () => {
    renderCard(session({ agent: 'gone-cli' }))
    expect(screen.getByText('gone-cli')).toBeTruthy()
  })
})
