/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor, within, act } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import SessionExplorer from './SessionExplorer'
import { setShownSessionOrder, shownSessionOrder } from '../utils/sessionNumbers'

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

/** Press Alt and let its 300 ms pass on a fake clock, so a busy machine cannot make it late. */
const holdAlt = () => {
  vi.useFakeTimers()
  try {
    fireEvent.keyDown(window, { key: 'Alt', code: 'AltLeft', altKey: true })
    act(() => {
      vi.advanceTimersByTime(350)
    })
  } finally {
    vi.useRealTimers()
  }
}

describe('SessionExplorer Alt+digit numbers', () => {
  const stub = () =>
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => ({
        ok: true,
        json: async () => (String(url).endsWith('/comms') ? { comms: [] } : payload),
      }))
    )

  it('shows each row its number only while Alt is held, and publishes the order shown', async () => {
    stub()
    render(
      <MemoryRouter>
        <SessionExplorer currentSessionName="web" mode="open" onModeChange={() => {}} />
      </MemoryRouter>
    )
    await screen.findByText('Needs you 1')
    expect(shownSessionOrder()).toEqual(['api', 'docs', 'web'])
    expect(screen.queryAllByTestId('slot-number')).toHaveLength(0)

    holdAlt()
    expect(screen.getAllByTestId('slot-number')).toHaveLength(3)
    expect(
      within(screen.getByTestId('explorer-row-docs')).getByTestId('slot-number').textContent
    ).toBe('2')

    fireEvent.keyUp(window, { key: 'Alt', code: 'AltLeft' })
    expect(screen.queryAllByTestId('slot-number')).toHaveLength(0)
  })

  it('keeps the numbers up for a number-pad digit', async () => {
    stub()
    render(
      <MemoryRouter>
        <SessionExplorer currentSessionName="web" mode="open" onModeChange={() => {}} />
      </MemoryRouter>
    )
    await screen.findByText('Needs you 1')
    holdAlt()
    expect(screen.getAllByTestId('slot-number')).toHaveLength(3)
    fireEvent.keyDown(window, { key: '9', code: 'Numpad9', altKey: true })
    expect(screen.getAllByTestId('slot-number')).toHaveLength(3)
  })

  it('publishes nothing before the first load, so the keys fall back meanwhile', () => {
    setShownSessionOrder(null)
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise(() => {}))
    )
    render(
      <MemoryRouter>
        <SessionExplorer currentSessionName="web" mode="open" onModeChange={() => {}} />
      </MemoryRouter>
    )
    expect(shownSessionOrder()).toBeNull()
  })

  it('a quick Alt+Left shows no numbers', async () => {
    stub()
    render(
      <MemoryRouter>
        <SessionExplorer currentSessionName="web" mode="open" onModeChange={() => {}} />
      </MemoryRouter>
    )
    await screen.findByText('Needs you 1')
    fireEvent.keyDown(window, { key: 'Alt', code: 'AltLeft', altKey: true })
    fireEvent.keyDown(window, { key: 'ArrowLeft', code: 'ArrowLeft', altKey: true })
    await new Promise((r) => setTimeout(r, 400))
    expect(screen.queryAllByTestId('slot-number')).toHaveLength(0)
  })

  it('with "Needs you" on, only the rows shown take a number', async () => {
    stub()
    render(
      <MemoryRouter>
        <SessionExplorer currentSessionName="web" mode="open" onModeChange={() => {}} />
      </MemoryRouter>
    )
    fireEvent.click(await screen.findByText('Needs you 1'))
    await waitFor(() => expect(shownSessionOrder()).toEqual(['api']))
  })
})
