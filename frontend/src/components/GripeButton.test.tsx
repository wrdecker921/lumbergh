/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { act, render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import Button from './GripeButton'
import { GripesProvider } from '../hooks/useGripes'
import Modal from './ui/Modal'
import { pickImages } from '../utils/gripeImages'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function stub(
  enabled: boolean,
  answer: object = { id: 'x', sent: true, waiting: 0 },
  ok = true,
  status: object = {}
) {
  const posts: FormData[] = []
  vi.stubGlobal('URL', { ...URL, createObjectURL: () => 'blob:x', revokeObjectURL: () => {} })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        posts.push(init.body as FormData)
        return { ok, status: ok ? 200 : 400, json: async () => answer }
      }
      return { ok: true, json: async () => ({ enabled, pending: 0, ...status }) }
    })
  )
  return posts
}

const GripeButton = () => (
  <MemoryRouter>
    <GripesProvider>
      <Button />
    </GripesProvider>
  </MemoryRouter>
)

const png = (name = 'a.png', size = 10) =>
  new File([new Uint8Array(size)], name, { type: 'image/png' })

describe('GripeButton', () => {
  it('shows nothing on a machine without the gripe config', async () => {
    stub(false)
    const { container } = render(<GripeButton />)
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    expect(container.innerHTML).toBe('')
  })

  it('sends the note, the page and the pictures, then closes', async () => {
    const posts = stub(true)
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    fireEvent.change(screen.getByTestId('gripe-note'), { target: { value: 'tabs too dark' } })
    fireEvent.change(screen.getByTestId('gripe-picker'), { target: { files: [png()] } })
    fireEvent.click(screen.getByTestId('gripe-send'))
    await waitFor(() => expect(screen.queryByTestId('gripe-note')).toBeNull())
    expect(screen.queryByTestId('gripe-result')).toBeNull()
    const form = posts[0]
    expect(form.get('note')).toBe('tabs too dark')
    expect(form.get('page')).toBe('/')
    expect(form.getAll('images')).toHaveLength(1)
  })

  it('sends on Ctrl+Enter or Cmd+Enter, never on plain Enter or with nothing to send', async () => {
    const posts = stub(true)
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    const note = screen.getByTestId('gripe-note')
    fireEvent.keyDown(note, { key: 'Enter', ctrlKey: true }) // empty: nothing to send
    fireEvent.change(note, { target: { value: 'tabs too dark' } })
    fireEvent.keyDown(note, { key: 'Enter' }) // a new line, not a send
    await new Promise((r) => setTimeout(r, 20))
    expect(posts).toHaveLength(0)
    fireEvent.keyDown(note, { key: 'Enter', metaKey: true })
    await waitFor(() => expect(screen.queryByTestId('gripe-note')).toBeNull())
    expect(posts).toHaveLength(1)
    expect(posts[0].get('note')).toBe('tabs too dark')
  })

  it('takes a pasted picture for itself, so the page does not also upload it', async () => {
    stub(true)
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    const seen: boolean[] = []
    const page = (e: Event) => seen.push(e.defaultPrevented)
    document.addEventListener('paste', page)
    try {
      fireEvent.paste(screen.getByTestId('gripe-note'), { clipboardData: { files: [png()] } })
    } finally {
      document.removeEventListener('paste', page)
    }
    expect(seen).toEqual([true]) // SessionDetail's Shared upload skips such a paste
    expect(await screen.findByAltText('Picture 1')).toBeTruthy()
  })

  it('takes a pasted picture wherever the cursor is while it is open, once', async () => {
    stub(true)
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    const seen: boolean[] = []
    const page = (e: Event) => seen.push(e.defaultPrevented)
    document.addEventListener('paste', page)
    try {
      fireEvent.paste(screen.getByText('Add picture'), { clipboardData: { files: [png('b.png')] } })
      fireEvent.paste(document.body, { clipboardData: { files: [png('c.png')] } })
    } finally {
      document.removeEventListener('paste', page)
    }
    expect(seen).toEqual([true, true]) // the page's Shared upload skips both
    expect(await screen.findByAltText('Picture 2')).toBeTruthy()
    expect(screen.queryByAltText('Picture 3')).toBeNull()
  })

  it('leaves a new draft open when one closed mid-send gets through', async () => {
    stub(true)
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    fireEvent.change(screen.getByTestId('gripe-note'), { target: { value: 'first' } })
    let answer = (_: object) => {}
    vi.mocked(fetch).mockImplementationOnce(
      () => new Promise((resolve) => (answer = resolve as typeof answer))
    )
    fireEvent.click(screen.getByTestId('gripe-send'))
    fireEvent.click(screen.getByText('✕'))
    fireEvent.click(screen.getByTestId('gripe-btn'))
    fireEvent.change(screen.getByTestId('gripe-note'), { target: { value: 'second' } })
    await act(async () => answer({ ok: true, status: 200, json: async () => ({ sent: true }) }))
    expect((screen.getByTestId('gripe-note') as HTMLTextAreaElement).value).toBe('second')
  })

  it('says when it was saved to send later, and shows a refusal as an alert', async () => {
    stub(true, { id: 'x', sent: false, waiting: 1 })
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    fireEvent.change(screen.getByTestId('gripe-note'), { target: { value: 'x' } })
    fireEvent.click(screen.getByTestId('gripe-send'))
    expect((await screen.findByTestId('gripe-result')).textContent).toMatch(/^Waiting to send/)

    cleanup()
    stub(true, { detail: 'picture 1 is not a PNG, JPEG or WebP image' }, false)
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    fireEvent.change(screen.getByTestId('gripe-note'), { target: { value: 'x' } })
    fireEvent.click(screen.getByTestId('gripe-send'))
    expect((await screen.findByRole('alert')).textContent).toMatch(/not a PNG/)
  })

  it('leaves the page behind it sharp and keeps the draft on an outside click', async () => {
    stub(true)
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    fireEvent.change(screen.getByTestId('gripe-note'), { target: { value: 'half typed' } })
    const backdrop = screen.getByTestId('modal-backdrop')
    expect(backdrop.className).not.toMatch(/blur|bg-bg-overlay/)
    fireEvent.click(backdrop)
    expect((screen.getByTestId('gripe-note') as HTMLTextAreaElement).value).toBe('half typed')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByTestId('gripe-note')).toBeNull()
  })

  it('moves when its title bar is dragged, and stays where it is dropped', async () => {
    stub(true)
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    const { box, header, drag } = dragging('Gripe about Lumbergh')
    drag(header)
    expect(box.style.left).toContain('140px')
    expect(box.style.top).toContain('70px')
    fireEvent.pointerMove(header, { pointerId: 1, clientX: 500, clientY: 500 })
    expect(box.style.left).toContain('140px')
  })

  it('does not drag from the close button, which still closes it', async () => {
    stub(true)
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    const { box, drag } = dragging('Gripe about Lumbergh')
    const close = screen.getByText('✕')
    drag(close)
    expect(box.style.left).toBe('')
    fireEvent.click(close)
    expect(screen.queryByTestId('gripe-note')).toBeNull()
  })

  it('leaves other modals fixed in place', () => {
    render(
      <Modal open onClose={() => {}} title="Settings">
        x
      </Modal>
    )
    const { box, header, drag } = dragging('Settings')
    drag(header)
    expect(box.style.left).toBe('')
  })
})

/** The modal's box (placed at 100,50) and header, and a 40,20 drag: press, move, let go. */
function dragging(title: string) {
  const header = screen.getByRole('heading', { name: title }).parentElement!
  const box = header.parentElement!
  box.getBoundingClientRect = () => new DOMRect(100, 50, 500, 300)
  header.setPointerCapture = () => {} // jsdom has none
  const drag = (from: Element) => {
    fireEvent.pointerDown(from, { pointerId: 1, button: 0, clientX: 200, clientY: 60 })
    fireEvent.pointerMove(from, { pointerId: 1, clientX: 240, clientY: 80 })
    fireEvent.pointerUp(from, { pointerId: 1 })
  }
  return { box, header, drag }
}

describe('pickImages', () => {
  it('keeps pictures within the limits and says why one was left out', () => {
    expect(pickImages([], [new File(['x'], 'a.gif', { type: 'image/gif' })]).problem).toMatch(/PNG/)
    expect(pickImages([], [png('big.png', 10 * 1024 * 1024 + 1)]).problem).toMatch(/10 MB/)
    const five = Array.from({ length: 5 }, (_, i) => png(`${i}.png`))
    const r = pickImages(five, [png('6.png')])
    expect(r.files).toHaveLength(5)
    expect(r.problem).toMatch(/At most 5/)
  })

  it('on the laptop says where it goes, what waits, and what was turned down', async () => {
    stub(true, { id: 'x', sent: false, waiting: 2 }, true, {
      local: false,
      pending: 2,
      refused: 'refused: the gripe is too big',
    })
    render(<GripeButton />)
    expect((await screen.findByTestId('gripe-waiting')).textContent).toBe('2')
    fireEvent.click(screen.getByTestId('gripe-btn'))
    const notes = screen.getByTestId('gripe-away').textContent
    expect(notes).toContain('Keep work screens out of pictures.')
    expect(notes).toContain('2 waiting to send')
    expect(notes).toContain('the gripe is too big')
    fireEvent.change(screen.getByTestId('gripe-note'), { target: { value: 'x' } })
    fireEvent.click(screen.getByTestId('gripe-send'))
    expect((await screen.findByTestId('gripe-result')).textContent).toMatch(/^Waiting to send/)
  })

  it('says none of that on the desktop', async () => {
    stub(true, undefined, true, { local: true, pending: 1 })
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    expect(screen.queryByTestId('gripe-away')).toBeNull()
    expect(screen.queryByTestId('gripe-waiting')).toBeNull()
  })
})

describe('GripeButton key', () => {
  it('opens the gripe form on Alt+G, with the note ready to type, and says so on the button', async () => {
    stub(true)
    render(<GripeButton />)
    const btn = await screen.findByTestId('gripe-btn')
    expect(btn.getAttribute('title')).toContain('Alt+G')
    const e = new KeyboardEvent('keydown', {
      key: 'g',
      code: 'KeyG',
      altKey: true,
      cancelable: true,
    })
    act(() => {
      window.dispatchEvent(e)
    })
    expect(e.defaultPrevented).toBe(true)
    const note = await screen.findByRole('textbox')
    expect(document.activeElement).toBe(note)
  })

  it('leaves Alt+Shift+G, Ctrl+Alt+G and plain G alone', async () => {
    stub(true)
    render(<GripeButton />)
    await screen.findByTestId('gripe-btn')
    for (const extra of [{ shiftKey: true }, { ctrlKey: true }, { altKey: false }]) {
      act(() => {
        window.dispatchEvent(
          new KeyboardEvent('keydown', { key: 'g', code: 'KeyG', altKey: true, ...extra })
        )
      })
    }
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('does nothing on a phone-width page', async () => {
    stub(true)
    vi.stubGlobal('matchMedia', () => ({ matches: false }))
    render(<GripeButton />)
    await screen.findByTestId('gripe-btn')
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'g', code: 'KeyG', altKey: true }))
    })
    expect(screen.queryByRole('textbox')).toBeNull()
  })
})

describe('GripeButton key, closing', () => {
  it('puts focus back where it was typing, and Escape closes only the form', async () => {
    stub(true)
    const under = vi.fn()
    window.addEventListener('keydown', (e) => e.key === 'Escape' && under())
    render(
      <>
        <input data-testid="where-typing" />
        <GripeButton />
      </>
    )
    await screen.findByTestId('gripe-btn')
    const typing = screen.getByTestId('where-typing')
    typing.focus()
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'g', code: 'KeyG', altKey: true }))
    })
    await waitFor(() => expect(document.querySelector('[data-gripe-note]')).not.toBeNull())
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    })
    await waitFor(() => expect(document.activeElement).toBe(typing))
    expect(under).not.toHaveBeenCalled()
    expect(document.querySelector('[data-gripe-note]')).toBeNull()
  })

  it('Alt+G with the form open but the note left brings focus back to the note', async () => {
    stub(true)
    render(
      <>
        <input data-testid="elsewhere" />
        <GripeButton />
      </>
    )
    await screen.findByTestId('gripe-btn')
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'g', code: 'KeyG', altKey: true }))
    })
    const note = await waitFor(() => {
      const n = document.querySelector('[data-gripe-note]')
      expect(n).not.toBeNull()
      return n as HTMLElement
    })
    screen.getByTestId('elsewhere').focus()
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'g', code: 'KeyG', altKey: true }))
    })
    expect(document.activeElement).toBe(note)
  })
})
