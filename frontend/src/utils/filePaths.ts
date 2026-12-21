/**
 * File paths in terminal output, for opening them in the Files tab (QUA-308).
 *
 * The text is whatever a program printed, so nothing here is trusted: a match only counts
 * when it names a file the session's own file list holds, and that list comes from the
 * server, which serves only the session's folder.
 */

export interface PathMatch {
  /** Where the text starts and ends in the line, as string offsets. */
  start: number
  end: number
  /** The file, relative to the session's folder, as the file list names it. */
  path: string
  /** A ":12" after it, if any. */
  line?: number
}

// A run of characters a path may hold, then an optional :line or :line:column.
const CANDIDATE = /[\w@~.+\-/]+(?::\d+(?::\d+)?)?/g
// Punctuation that ends a sentence or closes a bracket, not part of the name.
const TRAILING = /[.,;:)\]}'"`>]+$/

/** "a/./b/../c.ts" -> "a/c.ts"; null if it climbs out of the folder. */
export function normalize(path: string): string | null {
  const out: string[] = []
  for (const part of path.split('/')) {
    if (part === '' || part === '.') continue
    if (part === '..') {
      if (out.length === 0) return null
      out.pop()
    } else out.push(part)
  }
  return out.length ? out.join('/') : null
}

/** Where the session's folder is: each way of spelling it (/home and /var/home when one
 * links to the other), and the home ~ stands for. */
export interface Folder {
  roots: string[]
  homes?: string[]
}

/** The path a piece of text names, relative to the session's folder, or null if it is not
 * inside it. */
export function relativeTo(text: string, folder: Folder): string | null {
  if (text.startsWith('~/')) {
    // ~ is the home, spelled whichever way: the folder may be recorded under the other one.
    for (const home of folder.homes ?? []) {
      const found = relativeTo(`${home.replace(/\/+$/, '')}${text.slice(1)}`, folder)
      if (found) return found
    }
    return null
  }
  if (text.startsWith('~')) return null // another user's home
  if (!text.startsWith('/')) return normalize(text)
  // Climbing out with .. first, then match: /folder/../other is not inside.
  const whole = normalize(text)
  if (!whole) return null
  for (const root of folder.roots) {
    const base = normalize(root)
    if (base && whole.startsWith(`${base}/`)) return whole.slice(base.length + 1)
  }
  return null
}

/** Every file of `known` (relative paths) that `line` names, with where it stands. */
export function findPaths(line: string, known: Set<string>, folder: Folder): PathMatch[] {
  const found: PathMatch[] = []
  for (const m of line.matchAll(CANDIDATE)) {
    let text = m[0]
    const start = m.index ?? 0
    let lineNo: number | undefined
    const suffix = /:(\d+)(?::\d+)?$/.exec(text)
    if (suffix) {
      lineNo = Number(suffix[1])
      text = text.slice(0, suffix.index)
    }
    const trail = TRAILING.exec(text)
    if (trail) text = text.slice(0, trail.index)
    if (!text.includes('/') && !text.includes('.')) continue
    const path = relativeTo(text, folder)
    if (!path || !known.has(path)) continue
    const end = start + text.length + (suffix && !trail ? suffix[0].length : 0)
    found.push({ start, end, path, ...(lineNo && !trail ? { line: lineNo } : {}) })
  }
  return found
}
