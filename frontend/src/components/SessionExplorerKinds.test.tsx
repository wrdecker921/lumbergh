/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import SessionExplorer from './SessionExplorer'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  localStorage.clear()
})

function mount(sessions: object[]) {
  const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => ({
    ok: true,
    json: async () => (String(url).endsWith('/comms') ? { comms: [] } : { sessions }),
  }))
  vi.stubGlobal('fetch', fetchMock)
  render(
    <MemoryRouter>
      <SessionExplorer currentSessionName="x" mode="open" onModeChange={() => {}} />
    </MemoryRouter>
  )
  return fetchMock
}

const patches = (m: ReturnType<typeof mount>) =>
  m.mock.calls
    .filter((c) => c[1]?.method === 'PATCH')
    .map((c) => [String(c[0]).split('/').pop(), JSON.parse(String(c[1]?.body))])

describe('SessionExplorer groups on the server', () => {
  it("moves this browser's old pick to the server once, then forgets it locally", async () => {
    localStorage.setItem('lumbergh:sessionKinds', JSON.stringify({ api: 'research' }))
    const fetchMock = mount([{ name: 'api', alive: true, displayName: null, kind: null }])

    await waitFor(() => expect(patches(fetchMock)).toEqual([['api', { kind: 'research' }]]))
    await waitFor(() => expect(localStorage.getItem('lumbergh:sessionKinds')).toBeNull())
    expect(await screen.findByText('Research')).toBeTruthy()
  })

  it('leaves browser picks alone against a server that does not store groups', async () => {
    localStorage.setItem('lumbergh:sessionKinds', JSON.stringify({ api: 'research' }))
    const fetchMock = mount([{ name: 'api', alive: true, displayName: null }])

    expect(await screen.findByText('Research')).toBeTruthy()
    expect(patches(fetchMock)).toEqual([])
    expect(localStorage.getItem('lumbergh:sessionKinds')).not.toBeNull()
  })
})
