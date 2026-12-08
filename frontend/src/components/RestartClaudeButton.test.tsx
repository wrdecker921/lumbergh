/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import RestartClaudeButton from './RestartClaudeButton'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function stub(status: object | null) {
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === 'POST') return { ok: true, json: async () => ({ status: 'restarted' }) }
    return status ? { ok: true, json: async () => status } : { ok: false, json: async () => ({}) }
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('Restart Claude', () => {
  it('restarts after confirming, then closes the row', async () => {
    const fetchMock = stub({ available: true, reason: null })
    vi.stubGlobal('confirm', () => true)
    const onDone = vi.fn()
    render(<RestartClaudeButton sessionName="api" onDone={onDone} />)

    fireEvent.click(await screen.findByTestId('restart-claude'))

    await waitFor(() => expect(onDone).toHaveBeenCalled())
    expect(fetchMock.mock.calls.some((c) => c[1]?.method === 'POST')).toBe(true)
  })

  it('is disabled with the reason on a remote-control session', async () => {
    stub({ available: false, reason: 'this session runs remote control, not a chat' })
    render(<RestartClaudeButton sessionName="remote-control" onDone={() => {}} />)

    const btn = (await screen.findByTestId('restart-claude')) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(btn.title).toMatch(/remote control/)
  })

  it('stays hidden against an older server without the endpoint', async () => {
    const fetchMock = stub(null)
    render(<RestartClaudeButton sessionName="api" onDone={() => {}} />)

    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    expect(screen.queryByTestId('restart-claude')).toBeNull()
  })
})

describe('Restart Claude with scheduled work', () => {
  it('names what a restart would cancel and only then restarts', async () => {
    const fetchMock = stub({
      available: true,
      reason: null,
      scheduled: ['loop wake-up in ~5 min: watch CI'],
    })
    const asked: string[] = []
    vi.stubGlobal('confirm', (m: string) => asked.push(m) > 0)
    render(<RestartClaudeButton sessionName="soak" onDone={() => {}} />)
    fireEvent.click(await screen.findByTestId('restart-claude'))
    await waitFor(() =>
      expect(fetchMock.mock.calls.some((c) => c[1]?.method === 'POST')).toBe(true)
    )
    expect(asked[0]).toContain('would CANCEL')
    expect(asked[0]).toContain('watch CI')
    const post = fetchMock.mock.calls.find((c) => c[1]?.method === 'POST')!
    expect(String(post[0])).toMatch(/restart-agent\?confirm=true$/)
  })
})
