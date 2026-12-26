// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  createPictureSender,
  onPicturePaste,
  pastedPicture,
  uploadPicture,
} from './terminalPicturePaste'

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

describe('createPictureSender', () => {
  /** A server whose uploads finish when told to, and that notes what is sent. */
  const server = (sendStatus = 200) => {
    const uploads: ((r: Response) => void)[] = []
    const sent: { url: string; body: unknown }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init: RequestInit) => {
        if (url.endsWith('/shared/upload')) return new Promise((done) => uploads.push(done))
        sent.push({ url, body: JSON.parse(init.body as string) })
        return Promise.resolve(new Response('{}', { status: sendStatus }))
      })
    )
    return { uploads, sent }
  }
  const saved = (path: string) => Response.json({ path })

  it('pastes the path into its session, without Enter, and says so meanwhile', async () => {
    const { uploads, sent } = server()
    const notify = vi.fn()
    const done = createPictureSender('my session', notify)(png())
    expect(notify).toHaveBeenLastCalledWith({ text: 'Adding picture…', problem: false })
    uploads[0](saved('/s/a.png'))
    await done
    expect(sent).toHaveLength(1)
    expect(sent[0].url).toMatch(/\/session\/my%20session\/send$/)
    expect(sent[0].body).toEqual({ text: '/s/a.png ', send_enter: false, paste: true })
    expect(notify).toHaveBeenLastCalledWith(null)
  })

  it('keeps two pictures in the order they were pasted, and the notice until both are in', async () => {
    const { uploads, sent } = server()
    const notify = vi.fn()
    const send = createPictureSender('s', notify)
    const first = send(png())
    const second = send(png())
    expect(notify).toHaveBeenLastCalledWith({ text: 'Adding 2 pictures…', problem: false })
    uploads[1](saved('/s/b.png'))
    await new Promise((r) => setTimeout(r))
    expect(sent).toEqual([])
    uploads[0](saved('/s/a.png'))
    await first
    expect(notify).toHaveBeenLastCalledWith({ text: 'Adding picture…', problem: false })
    await second
    expect(sent.map((s) => (s.body as { text: string }).text)).toEqual(['/s/a.png ', '/s/b.png '])
    expect(notify).toHaveBeenLastCalledWith(null)
  })

  it('says when the upload fails, and still sends the next picture', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const { uploads, sent } = server()
    const notify = vi.fn()
    const send = createPictureSender('s', notify)
    const failed = send(png())
    uploads[0](new Response('', { status: 500 }))
    await failed
    expect(notify).toHaveBeenLastCalledWith({ text: "The picture didn't upload", problem: true })
    const next = send(png())
    uploads[1](saved('/s/b.png'))
    await next
    expect(sent).toHaveLength(1)
  })

  it('says when the picture is saved but does not reach the session', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const { uploads } = server(504)
    const notify = vi.fn()
    const done = createPictureSender('s', notify)(png())
    uploads[0](saved('/s/a.png'))
    await done
    expect(notify).toHaveBeenLastCalledWith({
      text: "The picture is in Shared, but didn't reach the session",
      problem: true,
    })
  })
})
