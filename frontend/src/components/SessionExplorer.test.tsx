/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import SessionExplorer from './SessionExplorer'

const payload = {
  sessions: [
    { name: 'api', alive: true, displayName: null, idleState: 'blocked' },
    { name: 'docs', alive: true, displayName: null, idleState: 'idle', unseen: true },
    { name: 'web', alive: true, displayName: null, idleState: 'working' },
  ],
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('SessionExplorer attention', () => {
  it('counts only sessions that are asking, and labels finished-while-away as done', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => ({
        ok: true,
        json: async () => (String(url).endsWith('/comms') ? { comms: [] } : payload),
      }))
    )
    render(
      <MemoryRouter>
        <SessionExplorer currentSessionName="web" mode="open" onModeChange={() => {}} />
      </MemoryRouter>
    )

    expect(await screen.findByText('Needs you 1')).toBeTruthy()
    expect(screen.getByText('1 need you')).toBeTruthy()
    expect(screen.getByText('needs you')).toBeTruthy()
    expect(screen.getByText('done')).toBeTruthy()
  })
})

describe('SessionExplorer update marker', () => {
  it('marks a session whose Claude Code shows "restart to apply"', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => ({
        ok: true,
        json: async () =>
          String(url).endsWith('/comms')
            ? { comms: [] }
            : {
                sessions: [
                  {
                    name: 'api',
                    alive: true,
                    displayName: null,
                    idleState: 'idle',
                    updatePending: true,
                  },
                  { name: 'web', alive: true, displayName: null, idleState: 'idle' },
                ],
              },
      }))
    )
    render(
      <MemoryRouter>
        <SessionExplorer currentSessionName="web" mode="open" onModeChange={() => {}} />
      </MemoryRouter>
    )
    expect(await screen.findAllByTestId('update-pending')).toHaveLength(1)
  })
})

describe('SessionExplorer scheduled clock', () => {
  it('shows a clock on a session that scheduled work for itself', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => ({
        ok: true,
        json: async () =>
          String(url).endsWith('/comms')
            ? { comms: [] }
            : {
                sessions: [
                  {
                    name: 'api',
                    alive: true,
                    displayName: null,
                    idleState: 'idle',
                    scheduled: ['check-in at 9:40 PM today: say hello'],
                  },
                  { name: 'web', alive: true, displayName: null, idleState: 'idle', scheduled: [] },
                ],
              },
      }))
    )
    render(
      <MemoryRouter>
        <SessionExplorer currentSessionName="web" mode="open" onModeChange={() => {}} />
      </MemoryRouter>
    )
    const clocks = await screen.findAllByTestId('scheduled-clock')
    expect(clocks).toHaveLength(1)
    expect(clocks[0].getAttribute('title')).toContain('say hello')
  })
})
