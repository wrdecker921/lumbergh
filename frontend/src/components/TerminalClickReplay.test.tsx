/**
 * @vitest-environment jsdom
 */
import { cleanup, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Terminal from './Terminal'

// Each mouseup that reaches xterm's screen activates the link under the pointer, as
// xterm's Linkifier does.
const linkOpened = vi.hoisted(() => vi.fn())

vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    element?: HTMLElement
    unicode = {}
    options = {}
    cols = 80
    rows = 24
    open(parent: HTMLElement) {
      this.element = parent.appendChild(document.createElement('div'))
      const screen = this.element.appendChild(document.createElement('div'))
      screen.dataset.testid = 'xterm-screen'
      screen.addEventListener('mouseup', () => linkOpened())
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
vi.mock('../hooks/useTerminalSocket', () => ({
  useTerminalSocket: () => ({
    send: vi.fn(),
    sendResize: vi.fn(),
    sendRefresh: vi.fn(),
    sendActivate: vi.fn(),
    sendDeactivate: vi.fn(),
    isConnected: false,
    error: null,
    sessionDead: false,
  }),
}))

const fire = (target: Element, type: string, buttons = 0) =>
  target.dispatchEvent(
    new MouseEvent(type, { bubbles: true, cancelable: true, button: 0, buttons, clientX: 5 })
  )

/** A plain left click as a browser with pointer events delivers it. */
const click = (target: Element) => {
  fire(target, 'pointerdown', 1)
  fire(target, 'mousedown', 1)
  fire(target, 'pointerup')
  fire(target, 'mouseup')
}

const xtermScreen = () => document.querySelector('[data-testid="xterm-screen"]') as Element

/** A drag that begins outside the terminal (a splitter, the sidebar edge) and ends on a
 * document mouseup listener, released with the pointer over the terminal. */
const dragFromOutsideEndingOverTerminal = () => {
  const splitter = document.body.appendChild(document.createElement('div'))
  const ended = vi.fn()
  splitter.addEventListener('mousedown', () => document.addEventListener('mouseup', ended))
  fire(splitter, 'pointerdown', 1)
  fire(splitter, 'mousedown', 1)
  fire(xtermScreen(), 'pointerup')
  fire(xtermScreen(), 'mouseup')
  document.removeEventListener('mouseup', ended)
  splitter.remove()
  return ended
}

beforeEach(() => {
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
    vi.fn(async () => Response.json({}))
  )
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('a plain click in the terminal', () => {
  it('reaches xterm once, so a link under it opens once', () => {
    render(<Terminal sessionName="one" />)
    click(xtermScreen())
    expect(linkOpened).toHaveBeenCalledOnce()
  })

  it('opens once on every click, not just the first', () => {
    render(<Terminal sessionName="one" />)
    click(xtermScreen())
    click(xtermScreen())
    expect(linkOpened).toHaveBeenCalledTimes(2)
  })

  it('does not swallow the release of a later drag that began outside the terminal', () => {
    render(<Terminal sessionName="one" />)
    click(xtermScreen())
    const ended = dragFromOutsideEndingOverTerminal()
    expect(ended).toHaveBeenCalledOnce()
  })

  it('does not swallow a later release when its own mouseup never came', () => {
    render(<Terminal sessionName="one" />)
    fire(xtermScreen(), 'pointerdown', 1)
    fire(xtermScreen(), 'mousedown', 1)
    fire(xtermScreen(), 'pointerup')
    const splitter = document.body.appendChild(document.createElement('div'))
    const ended = vi.fn()
    document.addEventListener('mouseup', ended)
    fire(splitter, 'pointerdown', 1)
    fire(splitter, 'mousedown', 1)
    fire(xtermScreen(), 'mouseup')
    document.removeEventListener('mouseup', ended)
    expect(ended).toHaveBeenCalledOnce()
  })
})
