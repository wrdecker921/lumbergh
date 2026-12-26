// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { onPicturePaste, pastedPicture, uploadPicture } from './terminalPicturePaste'

const png = () => new File(['x'], 'image.png', { type: 'image/png' })

/** A clipboard as the browser hands it over: `items` for the kinds, getData for text. */
const clipboard = (files: File[], text = '') =>
  ({
    items: files.map((f) => ({ kind: 'file', type: f.type, getAsFile: () => f })),
    getData: (type: string) => (type === 'text/plain' ? text : ''),
  }) as unknown as DataTransfer

const paste = (data: DataTransfer) => {
  const event = new Event('paste', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'clipboardData', { value: data })
  return event
}

afterEach(() => vi.unstubAllGlobals())

describe('pastedPicture', () => {
  it('finds a screenshot', () => {
    const shot = png()
    expect(pastedPicture(clipboard([shot]))).toBe(shot)
  })

  it('leaves text alone, also when a picture of it comes along (a spreadsheet copy)', () => {
    expect(pastedPicture(clipboard([], 'dictated words'))).toBeNull()
    expect(pastedPicture(clipboard([png()], 'a\tb'))).toBeNull()
  })

  it('leaves other files and an empty clipboard alone', () => {
    expect(
      pastedPicture(clipboard([new File(['x'], 'a.pdf', { type: 'application/pdf' })]))
    ).toBeNull()
    expect(pastedPicture(null)).toBeNull()
  })
})

describe('onPicturePaste', () => {
  /** xterm's shape: a textarea in an element, both listening and stopping the event there. */
  const terminal = () => {
    const element = document.createElement('div')
    const textarea = element.appendChild(document.createElement('textarea'))
    const xterm = vi.fn((e: Event) => e.stopPropagation())
    textarea.addEventListener('paste', xterm)
    element.addEventListener('paste', xterm)
    return { element, textarea, xterm }
  }

  it('takes a picture before xterm drops it, and only once', () => {
    const { element, textarea, xterm } = terminal()
    const take = vi.fn()
    onPicturePaste(element, take)
    const shot = png()
    const event = paste(clipboard([shot]))
    textarea.dispatchEvent(event)
    expect(take.mock.calls).toEqual([[shot]])
    expect(event.defaultPrevented).toBe(true)
    expect(xterm).not.toHaveBeenCalled()
  })

  it('leaves a text paste to xterm', () => {
    const { element, textarea, xterm } = terminal()
    const take = vi.fn()
    onPicturePaste(element, take)
    const event = paste(clipboard([], 'dictated words'))
    textarea.dispatchEvent(event)
    expect(take).not.toHaveBeenCalled()
    expect(event.defaultPrevented).toBe(false)
    expect(xterm).toHaveBeenCalled()
  })

  it('leaves a picture something else already took, and stops when told to', () => {
    const { element, textarea } = terminal()
    const take = vi.fn()
    const stop = onPicturePaste(element, take)
    const taken = paste(clipboard([png()]))
    taken.preventDefault()
    textarea.dispatchEvent(taken)
    stop()
    textarea.dispatchEvent(paste(clipboard([png()])))
    expect(take).not.toHaveBeenCalled()
  })
})

describe('an empty paste', () => {
  it('is reported, and a text paste is not', () => {
    const element = document.createElement('div')
    const nothing = vi.fn()
    onPicturePaste(element, vi.fn(), nothing)
    element.dispatchEvent(
      paste({ items: [{ type: 'text/plain' }], getData: () => 'words' } as unknown as DataTransfer)
    )
    expect(nothing).not.toHaveBeenCalled()
    element.dispatchEvent(paste(clipboard([])))
    expect(nothing).toHaveBeenCalledOnce()
  })
})

describe('uploadPicture', () => {
  it('uploads to Shared and answers with the path on the server', async () => {
    const fetchMock = vi.fn(async () => Response.json({ path: '/home/b/shared/screenshot_1.png' }))
    vi.stubGlobal('fetch', fetchMock)
    const shot = png()
    expect(await uploadPicture(shot)).toBe('/home/b/shared/screenshot_1.png')
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toMatch(/\/shared\/upload$/)
    expect((init.body as FormData).get('file')).toBeTruthy()
  })

  it('throws when the server refuses it', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('', { status: 500 }))
    )
    await expect(uploadPicture(png())).rejects.toThrow('500')
  })
})
