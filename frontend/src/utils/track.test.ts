/**
 * @vitest-environment jsdom
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { startTracking, track } from './track'

describe('counting what is used', () => {
  let stop = () => {}
  const sent = vi.fn(async (_url: string, _init: RequestInit) => ({ ok: true }))
  const events = () =>
    sent.mock.calls.flatMap(([, init]) => JSON.parse(String(init.body)).events as string[])

  beforeEach(() => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', sent)
    stop = startTracking()
  })
  afterEach(() => {
    vi.advanceTimersByTime(5000)
    stop()
    sent.mockClear()
    document.body.innerHTML = ''
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('counts a labelled click by its fixed name, and nothing about it', () => {
    document.body.innerHTML = `
      <button data-track="pr.review" title="Fix the Henderson export"><i>Review #48151</i></button>
      <button id="plain">acme-secret-repo</button>
      <button data-track="acme-secret-repo">x</button>
      <input value="hunter2" />`
    document.querySelector('i')!.click()
    document.getElementById('plain')!.click()
    ;(document.querySelectorAll('button')[2] as HTMLElement).click()
    document.querySelector('input')!.click()
    expect(sent).not.toHaveBeenCalled() // gathered first
    vi.advanceTimersByTime(3100)
    expect(sent).toHaveBeenCalledTimes(1)
    expect(sent.mock.calls[0][1].body).toBe('{"events":["pr.review"]}')
  })

  it('counts a page error without its message, and stops at a flood', () => {
    window.dispatchEvent(new ErrorEvent('error', { message: 'acme-secret-repo' }))
    for (let i = 0; i < 500; i++) track(i % 2 ? 'nav.home' : 'pr.list')
    vi.advanceTimersByTime(3100)
    expect(events()).toHaveLength(50)
    expect(JSON.stringify(sent.mock.calls)).not.toContain('acme')
  })

  it('takes a double click, or a double mount, as one', () => {
    track('nav.session')
    track('nav.session')
    vi.advanceTimersByTime(500)
    track('nav.session')
    vi.advanceTimersByTime(3100)
    expect(events()).toEqual(['nav.session', 'nav.session'])
  })

  it('never lets a failed send show', async () => {
    sent.mockRejectedValueOnce(new Error('down'))
    track('nav.home')
    await vi.advanceTimersByTimeAsync(3100)
    expect(sent).toHaveBeenCalledTimes(1)
  })
})
