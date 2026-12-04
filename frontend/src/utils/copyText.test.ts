/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { COPY_CONFIRM_LINES, copyText, largeCopyWarning } from './copyText'

afterEach(() => vi.unstubAllGlobals())

describe('copyText', () => {
  it('uses the Clipboard API in a secure context', async () => {
    const writeText = vi.fn(async () => {})
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    vi.stubGlobal('isSecureContext', true)

    expect(await copyText('# hi')).toBe(true)
    expect(writeText).toHaveBeenCalledWith('# hi')
  })

  it('falls back to execCommand when the Clipboard API refuses', async () => {
    vi.stubGlobal('navigator', {
      clipboard: { writeText: vi.fn(async () => Promise.reject(new Error('denied'))) },
    })
    vi.stubGlobal('isSecureContext', true)
    const exec = vi.fn(() => true)
    document.execCommand = exec

    expect(await copyText('raw')).toBe(true)
    expect(exec).toHaveBeenCalledWith('copy')
  })

  it('reports failure when everything refuses', async () => {
    vi.stubGlobal('navigator', {})
    vi.stubGlobal('isSecureContext', false)
    document.execCommand = vi.fn(() => false)

    expect(await copyText('raw')).toBe(false)
  })
})

describe('largeCopyWarning', () => {
  it('lets an ordinary file through without asking', () => {
    expect(largeCopyWarning('# Title\n\nSome text')).toBeNull()
  })

  it('asks before copying a very long file', () => {
    const text = 'x\n'.repeat(COPY_CONFIRM_LINES + 1)
    expect(largeCopyWarning(text)).toBe('Copy 40 KB (20,002 lines)?')
  })

  it('asks before copying a huge single-line file', () => {
    expect(largeCopyWarning('x'.repeat(2_000_000))).toMatch(/^Copy 2\.0 MB/)
  })
})
