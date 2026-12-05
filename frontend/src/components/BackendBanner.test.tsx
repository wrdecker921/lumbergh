/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import BackendBanner from './BackendBanner'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const serve = (res: object) =>
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => res)
  )

describe('BackendBanner (dev UI)', () => {
  it('says DEV backend when talking to the sandbox', async () => {
    serve({ ok: true, json: async () => ({ sandbox: true, dataDir: '/x' }) })
    render(<BackendBanner />)
    expect((await screen.findByTestId('backend-banner')).textContent).toMatch(/DEV backend/)
  })

  it('says PROD backend otherwise, including a server without the endpoint', async () => {
    serve({ ok: false, json: async () => ({}) })
    render(<BackendBanner />)
    expect((await screen.findByTestId('backend-banner')).textContent).toMatch(/PROD backend/)
  })
})
