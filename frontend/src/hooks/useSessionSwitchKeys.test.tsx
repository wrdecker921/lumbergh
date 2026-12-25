/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes, useParams } from 'react-router-dom'
import { useSessionSwitchKeys } from './useSessionSwitchKeys'
import { setShownSessionOrder } from '../utils/sessionNumbers'

vi.mock('./useMediaQuery', () => ({ useIsDesktop: () => true }))

function Page() {
  const { name } = useParams<{ name: string }>()
  useSessionSwitchKeys(name)
  return (
    <>
      <div data-testid="here">{name}</div>
      <Link to="/session/web">to web</Link>
    </>
  )
}

const mount = (start: string) =>
  render(
    <MemoryRouter initialEntries={[start]}>
      <Routes>
        <Route path="/session/:name" element={<Page />} />
        <Route path="/session/:name/term" element={<Page />} />
      </Routes>
    </MemoryRouter>
  )

afterEach(() => {
  cleanup()
  setShownSessionOrder(null)
  vi.unstubAllGlobals()
})

describe('Alt+digit', () => {
  it('goes to the row the sidebar shows in that slot, keeping /term, and blocks the browser', () => {
    setShownSessionOrder(['api', 'docs', 'web'])
    mount('/session/web/term')
    const ev = new KeyboardEvent('keydown', {
      key: '2',
      code: 'Digit2',
      altKey: true,
      cancelable: true,
    })
    fireEvent(window, ev)
    expect(ev.defaultPrevented).toBe(true)
    expect(screen.getByTestId('here').textContent).toBe('docs')
  })

  it('takes the number pad too, so Alt+Numpad9 never reaches the browser', () => {
    setShownSessionOrder(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i'])
    mount('/session/a')
    const ev = new KeyboardEvent('keydown', {
      key: '9',
      code: 'Numpad9',
      altKey: true,
      cancelable: true,
    })
    fireEvent(window, ev)
    expect(ev.defaultPrevented).toBe(true)
    expect(screen.getByTestId('here').textContent).toBe('i')
  })

  it('does nothing past the last row, and leaves Alt+Shift+digit alone', () => {
    setShownSessionOrder(['api', 'docs'])
    mount('/session/api')
    // No ninth row: the page still keeps Alt+9, so Chrome's "last tab" never runs.
    for (const code of ['Digit9', 'Numpad9']) {
      const ev = new KeyboardEvent('keydown', { key: '9', code, altKey: true, cancelable: true })
      fireEvent(window, ev)
      expect(ev.defaultPrevented).toBe(true)
    }
    const shifted = new KeyboardEvent('keydown', {
      key: '@',
      code: 'Digit2',
      altKey: true,
      shiftKey: true,
      cancelable: true,
    })
    fireEvent(window, shifted)
    expect(shifted.defaultPrevented).toBe(false)
    expect(screen.getByTestId('here').textContent).toBe('api')
  })

  it('with NumLock off, Alt+pad-arrow acts as Alt+arrow, not as a number', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({
          sessions: [
            { name: 'api', alive: true },
            { name: 'docs', alive: true },
          ],
        }),
      }))
    )
    setShownSessionOrder(['api', 'docs'])
    mount('/session/docs')
    fireEvent.keyDown(window, { key: 'ArrowLeft', code: 'Numpad4', altKey: true })
    await waitFor(() => expect(screen.getByTestId('here').textContent).toBe('api'))
  })

  it('falls back to the full sidebar order when no sidebar is mounted', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({
          sessions: [
            { name: 'api', alive: true },
            { name: 'docs', alive: true },
          ],
        }),
      }))
    )
    mount('/session/api')
    fireEvent.keyDown(window, { key: '0', code: 'Digit0', altKey: true })
    fireEvent.keyDown(window, { key: '2', code: 'Digit2', altKey: true })
    await waitFor(() => expect(screen.getByTestId('here').textContent).toBe('docs'))
  })
})

describe('when the keys stand aside', () => {
  const press = (target: Window | Element, init: KeyboardEventInit) => {
    const ev = new KeyboardEvent('keydown', {
      altKey: true,
      cancelable: true,
      bubbles: true,
      ...init,
    })
    fireEvent(target, ev)
    return ev
  }

  it('never switches from a text field; off macOS it still blocks Back and tab switching', () => {
    setShownSessionOrder(['api', 'docs'])
    mount('/session/api')
    const input = document.createElement('input')
    document.body.appendChild(input)
    expect(press(input, { key: '2', code: 'Digit2' }).defaultPrevented).toBe(true)
    expect(press(input, { key: 'ArrowLeft' }).defaultPrevented).toBe(true)
    // Alt+Down opens a dropdown, and nothing in the browser takes it: left to the field.
    expect(press(input, { key: 'ArrowDown' }).defaultPrevented).toBe(false)
    expect(screen.getByTestId('here').textContent).toBe('api')
    input.remove()
  })

  it('on macOS leaves Option+digit and Option+arrow to the field entirely', () => {
    const platform = vi.spyOn(navigator, 'platform', 'get').mockReturnValue('MacIntel')
    setShownSessionOrder(['api', 'docs'])
    mount('/session/api')
    const input = document.createElement('textarea')
    document.body.appendChild(input)
    expect(press(input, { key: '¡', code: 'Digit2' }).defaultPrevented).toBe(false)
    expect(press(input, { key: 'ArrowLeft' }).defaultPrevented).toBe(false)
    expect(screen.getByTestId('here').textContent).toBe('api')
    input.remove()
    platform.mockRestore()
  })

  it('a focused checkbox is not a text field', () => {
    setShownSessionOrder(['api', 'docs'])
    mount('/session/api')
    const box = document.createElement('input')
    box.type = 'checkbox'
    document.body.appendChild(box)
    press(box, { key: '2', code: 'Digit2' })
    expect(screen.getByTestId('here').textContent).toBe('docs')
    box.remove()
  })

  it('a slow lookup does not move you after you left the page another way', async () => {
    let answer: (v: unknown) => void = () => {}
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise((r) => {
            answer = r
          })
      )
    )
    setShownSessionOrder(['api', 'docs', 'web'])
    mount('/session/api')
    press(window, { key: 'ArrowRight' }) // waits on the server
    fireEvent.click(screen.getByText('to web')) // leave by mouse meanwhile
    expect(screen.getByTestId('here').textContent).toBe('web')
    answer({
      ok: true,
      json: async () => ({
        sessions: [
          { name: 'api', alive: true },
          { name: 'docs', alive: true },
        ],
      }),
    })
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.getByTestId('here').textContent).toBe('web')
  })

  it('a slow lookup for an earlier press does not move you after a later one', async () => {
    let answer: (v: unknown) => void = () => {}
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise((r) => {
            answer = r
          })
      )
    )
    setShownSessionOrder(['api', 'docs', 'web'])
    mount('/session/api')
    press(window, { key: 'ArrowRight' }) // waits on the server
    press(window, { key: '3', code: 'Digit3' }) // straight to web
    expect(screen.getByTestId('here').textContent).toBe('web')
    answer({
      ok: true,
      json: async () => ({
        sessions: [
          { name: 'api', alive: true },
          { name: 'docs', alive: true },
        ],
      }),
    })
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.getByTestId('here').textContent).toBe('web')
  })

  it("still works from the terminal's own hidden textarea", () => {
    setShownSessionOrder(['api', 'docs'])
    mount('/session/api')
    const ta = document.createElement('textarea')
    ta.className = 'xterm-helper-textarea'
    document.body.appendChild(ta)
    press(ta, { key: '2', code: 'Digit2' })
    expect(screen.getByTestId('here').textContent).toBe('docs')
    ta.remove()
  })

  it('does not switch from under an open dialog, but keeps the key from the browser', () => {
    setShownSessionOrder(['api', 'docs'])
    mount('/session/api')
    const dialog = document.createElement('div')
    dialog.setAttribute('aria-modal', 'true')
    document.body.appendChild(dialog)
    const ev = press(window, { key: '2', code: 'Digit2' })
    expect(ev.defaultPrevented).toBe(true)
    expect(screen.getByTestId('here').textContent).toBe('api')
    dialog.remove()
  })

  it('leaves Alt+Shift+arrow and Ctrl+Alt+arrow alone', () => {
    setShownSessionOrder(['api', 'docs'])
    mount('/session/api')
    expect(press(window, { key: 'ArrowRight', shiftKey: true }).defaultPrevented).toBe(false)
    expect(press(window, { key: 'ArrowDown', ctrlKey: true }).defaultPrevented).toBe(false)
  })
})
