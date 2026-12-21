import type { ILink, ILinkProvider, Terminal } from '@xterm/xterm'
import { getApiBase } from '../config'
import { findPaths, type Folder } from './filePaths'

const FRESH_MS = 30_000

/**
 * Makes file paths in the terminal into links that open the file in the Files tab: the
 * same gesture as a web link. A path counts only when the session's own file list (the
 * server's, which serves only that folder) holds it, so nothing else ever looks like one.
 */
export function fileLinks(
  term: Terminal,
  session: () => string,
  open: () => ((path: string, line?: number) => void) | undefined,
  /** Told when the pointer goes onto one of these links and off it again. */
  onHover: (over: boolean) => void = () => {}
): ILinkProvider {
  let list: { session: string; at: number; folder: Folder; known: Set<string> } | null = null
  let asking: Promise<void> | null = null

  const load = async (name: string) => {
    try {
      const res = await fetch(`${getApiBase()}/sessions/${encodeURIComponent(name)}/files`)
      const d = res.ok ? await res.json() : null
      const files: { path: string; type?: string }[] = Array.isArray(d?.files) ? d.files : []
      list = {
        session: name,
        at: Date.now(),
        folder: {
          roots: Array.isArray(d?.roots) ? d.roots.map(String) : d?.root ? [String(d.root)] : [],
          homes: Array.isArray(d?.homes) ? d.homes.map(String) : [],
        },
        known: new Set(files.filter((f) => f.type !== 'directory').map((f) => f.path)),
      }
    } catch {
      list = { session: name, at: Date.now(), folder: { roots: [] }, known: new Set() }
    }
  }

  return {
    provideLinks(y, callback) {
      const opener = open()
      const name = session()
      if (!opener || !name) return callback(undefined)
      const stale = !list || list.session !== name || Date.now() - list.at > FRESH_MS
      const ready = stale ? (asking ??= load(name).finally(() => (asking = null))) : null
      const answer = () => {
        const text = term.buffer.active.getLine(y - 1)?.translateToString(true) ?? ''
        const links: ILink[] = findPaths(
          text,
          list?.known ?? new Set(),
          list?.folder ?? { roots: [] }
        ).map((m) => ({
          // xterm counts cells from 1, inclusive at both ends.
          range: { start: { x: m.start + 1, y }, end: { x: m.end, y } },
          text: text.slice(m.start, m.end),
          decorations: { underline: true, pointerCursor: true },
          activate: (e: MouseEvent) => {
            if (e.button === 0) open()?.(m.path, m.line)
          },
          hover: () => onHover(true),
          leave: () => onHover(false),
        }))
        callback(links.length ? links : undefined)
      }
      if (ready) void ready.then(answer)
      else answer()
    },
  }
}
