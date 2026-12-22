/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import { Link, MemoryRouter } from 'react-router-dom'
import GripesPanel from './GripesPanel'
import GripesButton from './GripesButton'
import { GripesProvider } from '../hooks/useGripes'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const NOW = Date.now() / 1000
const rec = (id: string, status: string, extra: object = {}) => ({
  id,
  title: `title ${id}`,
  size: 'S',
  status,
  branch: null,
  session: null,
  summary: null,
  how_to_check: null,
  why: null,
  in_dev: false,
  created: NOW - 60,
  updated: NOW,
  merged_at: null,
  kept_at: null,
  shipped_at: null,
  ...extra,
})

function stub(gripes: object[], detail: object = {}, status: object = {}, list: object = {}) {
  const calls: { url: string; method: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const u = String(url)
      calls.push({
        url: u,
        method: init?.method ?? 'GET',
        body: init?.body ? JSON.parse(String(init.body)) : null,
      })
      const data = u.endsWith('/gripe/list')
        ? { gripes, version: 'v1', ...list }
        : u.endsWith('/gripe/version')
          ? { version: 'v1' }
          : u.endsWith('/detail')
            ? { ticket: null, note: null, page: null, images: [], ...detail }
            : u.endsWith('/gripe')
              ? { enabled: true, local: true, needs: 2, ...status }
              : { requested: true }
      return { ok: true, json: async () => data }
    })
  )
  return calls
}

const app = (at: string) =>
  render(
    <MemoryRouter initialEntries={[at]}>
      <GripesProvider>
        <GripesButton />
        <textarea data-testid="terminal" />
        <Link to="/session/b?tab=gripes">old link</Link>
        <Link to="/session/c">elsewhere</Link>
        <GripesPanel />
      </GripesProvider>
    </MemoryRouter>
  )

/** With the panel open, as an old link to the tab leaves it. */
const show = () => app('/session/a?tab=gripes')

describe('GripesPanel', () => {
  it('shows each gripe in its group with its next step', async () => {
    stub([
      rec('a', 'new'),
      rec('b', 'ready_to_try', { in_dev: true, how_to_check: 'open the form', session: 'w-b' }),
      rec('c', 'kept', { in_dev: true, kept_at: NOW - 2 * 86_400 }),
    ])
    show()
    expect(await screen.findByTestId('gripes-needs')).toBeTruthy()
    expect(screen.getByTestId('gripe-launch-a')).toBeTruthy()
    expect(screen.getByTestId('gripe-keep-b')).toBeTruthy()
    expect(screen.getByTestId('gripe-undo-b')).toBeTruthy()
    expect(screen.getByTestId('gripe-open-b').getAttribute('href')).toBe('/session/w-b')
    expect(screen.getByText('open the form')).toBeTruthy()
    expect(screen.getByTestId('gripe-age-c').textContent).toBe('in dev 2d')
    expect(screen.getByTestId('gripe-unkeep-c')).toBeTruthy()
  })

  it('names the gripe a split-off new part came from', async () => {
    stub([rec('w', 'feature', { split_from: '20261218-110000-cccc' }), rec('n', 'new')])
    show()
    expect((await screen.findByTestId('gripe-split-w')).textContent).toBe(
      'the new part of gripe cccc'
    )
    expect(screen.queryByTestId('gripe-split-n')).toBeNull()
  })

  it('launches, and keeps by asking the flow', async () => {
    const calls = stub([rec('a', 'new'), rec('b', 'ready_to_try', { in_dev: true })])
    show()
    fireEvent.click(await screen.findByTestId('gripe-launch-a'))
    fireEvent.click(screen.getByTestId('gripe-keep-b'))
    await waitFor(() => expect(calls.filter((c) => c.method === 'POST')).toHaveLength(2))
    const posts = calls.filter((c) => c.method === 'POST')
    expect(posts[0].url).toMatch(/\/gripe\/a\/launch$/)
    expect(posts[0].body).toEqual({})
    expect(posts[1].url).toMatch(/\/gripe\/b\/keep$/)
    expect(await screen.findByTestId('gripe-asked-b')).toBeTruthy()
  })

  it('says why a gripe is held or in line, and both can be launched now', async () => {
    stub([
      rec('a', 'new', { why: 'size M: a bigger change' }),
      rec('b', 'queued', { why: '2 others are running' }),
      rec('c', 'feature', { why: 'a new button' }),
    ])
    show()
    expect(await screen.findByText('size M: a bigger change')).toBeTruthy()
    expect(screen.getByTestId('gripes-queued').textContent).toContain('2 others are running')
    expect(screen.getByTestId('gripe-launch-a')).toBeTruthy()
    expect(screen.getByTestId('gripe-launch-b')).toBeTruthy()
    expect(screen.getByTestId('gripes-feature').textContent).toContain('a new button')
    expect(screen.getByTestId('gripe-launch-c')).toBeTruthy()
  })

  it('sends a feature to Linear only when pressed, and does not list it afterwards', async () => {
    const calls = stub(
      [
        rec('f', 'feature', { why: 'a new graph' }),
        rec('n', 'new'),
        rec('l', 'in_linear', { linear_at: NOW }),
      ],
      {},
      {},
      { linear: { problem: null } }
    )
    show()
    const send = await screen.findByTestId('gripe-linear-f')
    expect(screen.queryByTestId('gripe-linear-n')).toBeNull()
    expect(screen.queryByTestId('gripes-linear-hint')).toBeNull()
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0)
    fireEvent.click(send)
    fireEvent.click(send) // a second press does nothing
    expect((await screen.findByText('Sending…')).hasAttribute('disabled')).toBe(true)
    const posts = calls.filter((c) => c.method === 'POST')
    expect(posts.map((c) => c.url.replace(/^.*\/gripe/, ''))).toEqual(['/f/linear'])
    expect(screen.queryByTestId('gripe-row-l')).toBeNull()
  })

  it('keeps the Linear button there but off, with the reason, until the key is set up', async () => {
    const off = { linear: { problem: 'the Linear key is not set up yet' } }
    stub([rec('f', 'feature')], {}, {}, off)
    show()
    const send = await screen.findByTestId('gripe-linear-f')
    expect(send.hasAttribute('disabled')).toBe(true)
    expect(screen.getByTestId('gripes-linear-hint').textContent).toContain('not set up yet')
    expect(screen.getByTestId('gripe-launch-f').hasAttribute('disabled')).toBe(false)
    cleanup()
    stub([rec('f', 'feature')]) // no Linear team set on this machine
    show()
    await screen.findByTestId('gripe-launch-f')
    expect(screen.queryByTestId('gripe-linear-f')).toBeNull()
  })

  it('asks before Drop stops a worker', async () => {
    const calls = stub([rec('a', 'working', { session: 'w' }), rec('b', 'new')])
    const confirm = vi.fn(() => false)
    vi.stubGlobal('confirm', confirm)
    show()
    fireEvent.click(await screen.findByTestId('gripe-drop-a'))
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0)
    confirm.mockReturnValue(true)
    fireEvent.click(screen.getByTestId('gripe-drop-a'))
    fireEvent.click(screen.getByTestId('gripe-drop-b'))
    await waitFor(() => expect(calls.filter((c) => c.method === 'POST')).toHaveLength(2))
    expect(confirm).toHaveBeenCalledTimes(2) // not for one nobody is working on
  })

  it('shows the gripe and ticket as plain text, never as markup', async () => {
    stub([rec('a', 'new')], {
      ticket: '# T\n<img src=x onerror=alert(1)>',
      note: '<b>bold?</b>',
      images: ['img-1.png'],
    })
    const { container } = show()
    fireEvent.click(await screen.findByTestId('gripe-expand-a'))
    expect(await screen.findByText('<b>bold?</b>')).toBeTruthy()
    expect(container.querySelector('b')).toBeNull()
    const imgs = [...container.querySelectorAll('img')].map((i) => i.getAttribute('src'))
    expect(imgs).toEqual([expect.stringMatching(/\/gripe\/a\/image\/img-1\.png$/)])
  })

  it('opens from the header button over any page, and closes without losing his place', async () => {
    stub([rec('a', 'new')])
    app('/')
    const button = await screen.findByTestId('gripes-btn')
    expect(screen.queryByTestId('gripes-panel')).toBeNull()
    screen.getByTestId('terminal').focus()
    fireEvent.click(button)
    expect(await screen.findByTestId('gripe-row-a')).toBeTruthy()
    fireEvent.click(screen.getByText('elsewhere')) // it stays while he moves about
    expect(screen.getByTestId('gripes-panel')).toBeTruthy()
    fireEvent.click(screen.getByTestId('gripes-close'))
    expect(screen.queryByTestId('gripes-panel')).toBeNull()
    expect(document.activeElement).toBe(screen.getByTestId('terminal'))
  })

  it('closes on Esc, but not on one typed into the page or meant for a dialog', async () => {
    stub([])
    show()
    const panel = await screen.findByTestId('gripes-panel')
    fireEvent.keyDown(screen.getByTestId('terminal'), { key: 'Escape' })
    expect(screen.queryByTestId('gripes-panel')).toBeTruthy()
    const dialog = document.createElement('div')
    dialog.className = 'fixed inset-0'
    document.body.append(dialog)
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(screen.queryByTestId('gripes-panel')).toBeTruthy()
    dialog.remove()
    fireEvent.keyDown(panel, { key: 'Escape' })
    expect(screen.queryByTestId('gripes-panel')).toBeNull()
  })

  it('opens from an old link to the tab, also when it is followed later', async () => {
    stub([])
    app('/')
    await screen.findByTestId('gripes-btn')
    fireEvent.click(screen.getByText('old link'))
    fireEvent.click(await screen.findByTestId('gripes-close'))
    expect(screen.queryByTestId('gripes-panel')).toBeNull()
    fireEvent.click(screen.getByText('old link'))
    expect(await screen.findByTestId('gripes-panel')).toBeTruthy()
  })

  it('counts what waits on him: from one small request, then from the open list', async () => {
    const calls = stub([
      rec('a', 'new'),
      rec('b', 'ready_to_try', { in_dev: true }),
      rec('c', 'needs_a_look'),
      rec('d', 'feature'),
      rec('e', 'queued'),
      rec('f', 'working'),
      rec('g', 'kept'),
    ])
    app('/')
    expect((await screen.findByTestId('gripes-count')).textContent).toBe('2')
    expect(calls.map((c) => c.url.replace(/^.*\/gripe/, ''))).toEqual([''])
    fireEvent.click(screen.getByTestId('gripes-btn'))
    await waitFor(() => expect(screen.getByTestId('gripes-count').textContent).toBe('3'))
  })

  it('asks again when the server is restarting as the page opens', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, advanceTimeDelta: 200 })
    stub([])
    const answer = fetch as unknown as ReturnType<typeof vi.fn>
    answer.mockResolvedValueOnce({ ok: false, status: 500, json: async () => ({}) })
    answer.mockRejectedValueOnce(new Error('connection refused'))
    app('/')
    expect(await screen.findByTestId('gripes-btn', {}, { timeout: 15_000 })).toBeTruthy()
    vi.useRealTimers()
  }, 15_000)

  it('shows no number at nothing, and no button where gripes are not kept', async () => {
    stub([], {}, { needs: 0 })
    app('/')
    await screen.findByTestId('gripes-btn')
    expect(screen.queryByTestId('gripes-count')).toBeNull()
    cleanup()
    stub([], {}, { local: false })
    const { container } = app('/?tab=gripes')
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    await new Promise((r) => setTimeout(r, 20))
    expect(container.querySelector('[data-testid^="gripes-"]')).toBeNull()
  })

  it('says the whole reason, and offers both ways on for a second version', async () => {
    const why =
      'The first version is on dev, the second is waiting: it needs your OK, because it changes backend/lumbergh/usage.py'
    const held = { in_dev: true, session: 'w', why }
    const calls = stub([
      rec('a', 'needs_a_look', { ...held, second: { merge: true, head: 'abc' } }),
      rec('b', 'needs_a_look', { ...held, second: { merge: false, head: 'abc' } }),
      rec('c', 'kept', { in_dev: true, left_out: 'gripe/c' }),
    ])
    show()
    const note = await screen.findByTestId('gripe-why-a')
    expect(note.textContent).toBe(why)
    expect(note.className).not.toContain('truncate')
    expect(screen.getByTestId('gripe-merge-a').textContent).toBe('Merge the second')
    expect(screen.getByTestId('gripe-keep-a').textContent).toBe('Keep the first')
    expect(screen.getByTestId('gripe-undo-a')).toBeTruthy()
    // One that needs a hand can't be pressed; the other way on can.
    expect((screen.getByTestId('gripe-merge-b') as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByTestId('gripe-keep-b') as HTMLButtonElement).disabled).toBe(false)
    expect(screen.getByTestId('gripe-why-c').textContent).toContain('still on branch gripe/c')
    fireEvent.click(screen.getByTestId('gripe-merge-a'))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/gripe/a/merge'))).toBe(true)
    )
    cleanup()
    const again = stub([
      rec('a', 'needs_a_look', { ...held, second: { merge: true, head: 'abc' }, merging: true }),
      rec('d', 'needs_a_look', { ...held, second: { merge: true, head: 'abc' } }),
    ])
    show()
    expect((await screen.findByTestId('gripe-merge-a')).textContent).toBe('Testing…')
    // While it waits he can still choose otherwise, but not ask for it twice.
    expect((screen.getByTestId('gripe-merge-a') as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByTestId('gripe-undo-a') as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(screen.getByTestId('gripe-keep-d'))
    await waitFor(() =>
      expect(again.find((c) => c.url.endsWith('/d/keep_first'))?.body).toEqual({ head: 'abc' })
    )
  })
})
