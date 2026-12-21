/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import type { ILink, Terminal } from '@xterm/xterm'
import { fileLinks } from './fileLinks'

afterEach(() => vi.unstubAllGlobals())

const term = (line: string) =>
  ({
    buffer: { active: { getLine: () => ({ translateToString: () => line }) } },
  }) as unknown as Terminal

function links(line: string, open = vi.fn(), hover = vi.fn()): Promise<ILink[]> {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({
      ok: true,
      json: async () => ({
        files: [
          { path: 'src/app.ts', type: 'file' },
          { path: 'src', type: 'directory' },
        ],
        roots: ['/r'],
        homes: [],
      }),
    }))
  )
  const provider = fileLinks(
    term(line),
    () => 's',
    () => open,
    hover
  )
  return new Promise((done) => provider.provideLinks(1, (found) => done(found ?? [])))
}

describe('file links in the terminal', () => {
  it('opens the file, and says when the pointer is on the link so the click stays here', async () => {
    const open = vi.fn()
    const hover = vi.fn()
    const [link] = await links('see src/app.ts:3', open, hover)
    expect(link.text).toBe('src/app.ts:3')
    expect(link.range).toEqual({ start: { x: 5, y: 1 }, end: { x: 16, y: 1 } })
    link.hover?.(new MouseEvent('mousemove'), link.text)
    expect(hover).toHaveBeenLastCalledWith(true)
    link.leave?.(new MouseEvent('mousemove'), link.text)
    expect(hover).toHaveBeenLastCalledWith(false)
    link.activate(new MouseEvent('mouseup'), link.text)
    expect(open).toHaveBeenCalledWith('src/app.ts', 3)
  })

  it('opens nothing for a middle or right click on the link', async () => {
    const open = vi.fn()
    const [link] = await links('see src/app.ts', open)
    link.activate(new MouseEvent('mouseup', { button: 1 }), link.text)
    link.activate(new MouseEvent('mouseup', { button: 2 }), link.text)
    expect(open).not.toHaveBeenCalled()
  })

  it('does not make a folder a link', async () => {
    expect(await links('cd src')).toEqual([])
  })

  it('offers nothing for a line without a known file', async () => {
    expect(await links('nothing here, not even src/other.ts')).toEqual([])
  })
})
