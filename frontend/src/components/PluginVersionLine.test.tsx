/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import PluginVersionLine from './PluginVersionLine'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('PluginVersionLine', () => {
  it('shows both versions and updates through the server', async () => {
    const fetchMock = vi.fn(async (url: string) => ({
      ok: true,
      json: async () =>
        String(url).endsWith('/update')
          ? { ok: true, detail: 'updated to 0.6.0; new sessions use it' }
          : {
              enabled: true,
              plugin: 'flow',
              installed: '0.5.0',
              verified: { version: '0.6.0', tag: 'flow--v0.6.0' },
              pointsAtCopy: true,
              updateAvailable: true,
            },
    }))
    vi.stubGlobal('fetch', fetchMock)
    render(<PluginVersionLine />)
    expect(await screen.findByText(/installed 0.5.0, newest signed 0.6.0/)).toBeTruthy()
    fireEvent.click(screen.getByText('Update'))
    expect(await screen.findByText('updated to 0.6.0; new sessions use it')).toBeTruthy()
    await waitFor(() =>
      expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith('/plugin-follow/update'))).toBe(
        true
      )
    )
  })

  it('shows nothing where it is off', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({ enabled: false }) }))
    vi.stubGlobal('fetch', fetchMock)
    render(<PluginVersionLine />)
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    expect(screen.queryByTestId('plugin-version')).toBeNull()
  })
})
