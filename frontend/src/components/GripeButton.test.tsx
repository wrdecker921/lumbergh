/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import GripeButton from './GripeButton'
import { pickImages } from '../utils/gripeImages'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function stub(enabled: boolean, answer: object = { id: 'x', sent: true, waiting: 0 }, ok = true) {
  const posts: FormData[] = []
  vi.stubGlobal('URL', { ...URL, createObjectURL: () => 'blob:x', revokeObjectURL: () => {} })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        posts.push(init.body as FormData)
        return { ok, status: ok ? 200 : 400, json: async () => answer }
      }
      return { ok: true, json: async () => ({ enabled, pending: 0 }) }
    })
  )
  return posts
}

const png = (name = 'a.png', size = 10) =>
  new File([new Uint8Array(size)], name, { type: 'image/png' })

describe('GripeButton', () => {
  it('shows nothing on a machine without the gripe config', async () => {
    stub(false)
    const { container } = render(<GripeButton />)
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    expect(container.innerHTML).toBe('')
  })

  it('sends the note, the page and the pictures, then says it was sent', async () => {
    const posts = stub(true)
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    fireEvent.change(screen.getByTestId('gripe-note'), { target: { value: 'tabs too dark' } })
    fireEvent.change(screen.getByTestId('gripe-picker'), { target: { files: [png()] } })
    fireEvent.click(screen.getByTestId('gripe-send'))
    expect((await screen.findByTestId('gripe-result')).textContent).toMatch(/^Sent/)
    const form = posts[0]
    expect(form.get('note')).toBe('tabs too dark')
    expect(form.get('page')).toBe('/')
    expect(form.getAll('images')).toHaveLength(1)
  })

  it('says when it was saved to send later, and shows a refusal as an alert', async () => {
    stub(true, { id: 'x', sent: false, waiting: 1 })
    render(<GripeButton />)
    fireEvent.click(await screen.findByTestId('gripe-btn'))
    fireEvent.change(screen.getByTestId('gripe-note'), { target: { value: 'x' } })
    fireEvent.click(screen.getByTestId('gripe-send'))
    expect((await screen.findByTestId('gripe-result')).textContent).toMatch(/^Saved/)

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
})

describe('pickImages', () => {
  it('keeps pictures within the limits and says why one was left out', () => {
    expect(pickImages([], [new File(['x'], 'a.gif', { type: 'image/gif' })]).problem).toMatch(/PNG/)
    expect(pickImages([], [png('big.png', 10 * 1024 * 1024 + 1)]).problem).toMatch(/10 MB/)
    const five = Array.from({ length: 5 }, (_, i) => png(`${i}.png`))
    const r = pickImages(five, [png('6.png')])
    expect(r.files).toHaveLength(5)
    expect(r.problem).toMatch(/At most 5/)
  })
})
