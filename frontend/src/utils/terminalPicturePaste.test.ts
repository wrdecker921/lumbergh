// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  createPictureSender,
  onPicturePaste,
  pastedPictures,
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

describe('pastedPictures', () => {
  it('finds every picture', () => {
    const shot = png()
    expect(pastedPictures(clipboard([shot, shot]))).toEqual([shot, shot])
  })

  it('leaves text alone, also when a picture of it comes along (a spreadsheet copy)', () => {
    expect(pastedPictures(clipboard([], 'dictated words'))).toEqual([])
    expect(pastedPictures(clipboard([png()], 'a\tb'))).toEqual([])
  })

  it('leaves other files and an empty clipboard alone', () => {
    expect(
      pastedPictures(clipboard([new File(['x'], 'a.pdf', { type: 'application/pdf' })]))
    ).toEqual([])
    expect(pastedPictures(null)).toEqual([])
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
    const adding = vi.fn()
    const problem = vi.fn()
    const done = createPictureSender('my session', adding, problem)(png())
    expect(adding).toHaveBeenLastCalledWith(1)
    uploads[0](saved('/s/a.png'))
    await done
    expect(sent).toHaveLength(1)
    expect(sent[0].url).toMatch(/\/session\/my%20session\/send$/)
    expect(sent[0].body).toEqual({ text: '/s/a.png ', send_enter: false, paste: true })
    expect(adding).toHaveBeenLastCalledWith(0)
    expect(problem).not.toHaveBeenCalled()
  })

  it('keeps two pictures in the order they were pasted, and the notice until both are in', async () => {
    const { uploads, sent } = server()
    const adding = vi.fn()
    const problem = vi.fn()
    const send = createPictureSender('s', adding, problem)
    const first = send(png())
    const second = send(png())
    expect(adding).toHaveBeenLastCalledWith(2)
    uploads[1](saved('/s/b.png'))
    await new Promise((r) => setTimeout(r))
    expect(sent).toEqual([])
    uploads[0](saved('/s/a.png'))
    await first
    expect(adding).toHaveBeenLastCalledWith(1)
    await second
    expect(sent.map((s) => (s.body as { text: string }).text)).toEqual(['/s/a.png ', '/s/b.png '])
    expect(adding).toHaveBeenLastCalledWith(0)
    expect(problem).not.toHaveBeenCalled()
  })

  it('keeps the order when the terminal was left and opened again in between', async () => {
    const { uploads, sent } = server()
    const first = createPictureSender('s', vi.fn(), vi.fn())(png())
    const second = createPictureSender('s', vi.fn(), vi.fn())(png())
    uploads[1](saved('/s/b.png'))
    await new Promise((r) => setTimeout(r))
    expect(sent).toEqual([])
    uploads[0](saved('/s/a.png'))
    await Promise.all([first, second])
    expect(sent.map((s) => (s.body as { text: string }).text)).toEqual(['/s/a.png ', '/s/b.png '])
  })

  it('says when the upload fails, and still sends the next picture', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const { uploads, sent } = server()
    const adding = vi.fn()
    const problem = vi.fn()
    const send = createPictureSender('s', adding, problem)
    const failed = send(png())
    uploads[0](new Response('', { status: 500 }))
    await failed
    expect(problem.mock.calls).toEqual([["The picture didn't upload"]])
    const next = send(png())
    uploads[1](saved('/s/b.png'))
    await next
    expect(sent).toHaveLength(1)
  })

  it('says when the picture is saved but does not reach the session', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const { uploads } = server(504)
    const adding = vi.fn()
    const problem = vi.fn()
    const done = createPictureSender('s', adding, problem)(png())
    uploads[0](saved('/s/a.png'))
    await done
    expect(problem.mock.calls).toEqual([["The picture is in Shared, but didn't reach the session"]])
  })
})
