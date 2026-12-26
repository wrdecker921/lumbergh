/**
 * @vitest-environment jsdom
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Terminal from './Terminal'

const send = vi.hoisted(() => vi.fn())
const xtermPaste = vi.hoisted(() => vi.fn())

// xterm's shape as far as a paste goes: a textarea in an element, whose own listener takes
// the text and stops the event there.
vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    element?: HTMLElement
    unicode = {}
    options = {}
    cols = 80
    rows = 24
    open(parent: HTMLElement) {
      this.element = parent.appendChild(document.createElement('div'))
      const textarea = this.element.appendChild(document.createElement('textarea'))
      textarea.dataset.testid = 'xterm-textarea'
      textarea.addEventListener('paste', (e) => {
        e.stopPropagation()
        xtermPaste()
      })
    }
    loadAddon() {}
    onData() {}
    onBell() {}
    onSelectionChange() {}
    attachCustomKeyEventHandler() {}
    registerLinkProvider() {
      return { dispose() {} }
    }
    refresh() {}
    focus() {}
    dispose() {}
  },
}))
vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit() {}
  },
}))
vi.mock('@xterm/addon-web-links', () => ({ WebLinksAddon: class {} }))
vi.mock('@xterm/addon-unicode11', () => ({ Unicode11Addon: class {} }))
vi.mock('./TerminalHeader', () => ({ default: () => null }))
vi.mock('./conversation/ConversationView', () => ({ default: () => null }))
vi.mock('../hooks/useTheme', () => ({ useTheme: () => ({ theme: 'dark' }) }))
// A socket that is down: a picture must get through, or say so, without it.
vi.mock('../hooks/useTerminalSocket', () => ({
  useTerminalSocket: () => ({
    send,
    sendResize: vi.fn(),
    sendRefresh: vi.fn(),
    sendActivate: vi.fn(),
    sendDeactivate: vi.fn(),
    isConnected: false,
    error: null,
    sessionDead: false,
  }),
}))

const clipboard = (files: File[], text = '') => ({
  clipboardData: {
    items: [
      ...files.map((f) => ({ kind: 'file', type: f.type, getAsFile: () => f })),
      ...(text ? [{ kind: 'string', type: 'text/plain' }] : []),
    ],
    getData: () => text,
  },
})
const png = () => new File(['x'], 'image.png', { type: 'image/png' })

let sent: { url: string; body: unknown }[]

beforeEach(() => {
  sent = []
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    }
  )
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/shared/upload')) return Response.json({ path: '/shared/a.png' })
      if (url.endsWith('/send')) sent.push({ url, body: JSON.parse(init?.body as string) })
      return Response.json({})
    })
  )
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('a paste in the terminal', () => {
  it('sends a picture to the session as a pasted path, though the socket is down', async () => {
    render(<Terminal sessionName="one" />)
    fireEvent.paste(screen.getByTestId('xterm-textarea'), clipboard([png()]))
    expect(screen.getByText('Adding picture…')).toBeTruthy()
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0].url).toMatch(/\/session\/one\/send$/)
    expect(sent[0].body).toEqual({ text: '/shared/a.png ', send_enter: false, paste: true })
    await waitFor(() => expect(screen.queryByText('Adding picture…')).toBeNull())
    expect(xtermPaste).not.toHaveBeenCalled()
    expect(send).not.toHaveBeenCalled()
  })

  it('leaves text to xterm', () => {
    render(<Terminal sessionName="one" />)
    fireEvent.paste(screen.getByTestId('xterm-textarea'), clipboard([], 'dictated words'))
    expect(xtermPaste).toHaveBeenCalledOnce()
    expect(screen.queryByText(/picture/)).toBeNull()
  })

  it('says when a paste brought nothing', () => {
    render(<Terminal sessionName="one" />)
    fireEvent.paste(screen.getByTestId('xterm-textarea'), clipboard([]))
    expect(screen.getByText(/No text or picture in that paste/)).toBeTruthy()
  })

  it('sends a picture to the session it was pasted in, after a switch to another', async () => {
    const { rerender } = render(<Terminal sessionName="one" />)
    fireEvent.paste(screen.getByTestId('xterm-textarea'), clipboard([png()]))
    rerender(<Terminal sessionName="two" />)
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0].url).toMatch(/\/session\/one\/send$/)
    expect(screen.queryByText('Adding picture…')).toBeNull()
  })
})
