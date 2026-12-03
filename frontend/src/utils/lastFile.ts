/** The file preview each session last showed, remembered per browser tab.
 *
 * sessionStorage rather than localStorage: it survives switching sessions and
 * reloading, is private to this tab (two tabs can look at different files), and
 * is dropped when the tab closes — so a stale path never outlives the work. */
const PREFIX = 'lumbergh:lastFile:'

const keyFor = (session: string | undefined) => `${PREFIX}${session ?? ''}`

export function readLastFile(session: string | undefined): string | null {
  try {
    return sessionStorage.getItem(keyFor(session))
  } catch {
    return null
  }
}

export function writeLastFile(session: string | undefined, path: string | null) {
  try {
    if (path) sessionStorage.setItem(keyFor(session), path)
    else sessionStorage.removeItem(keyFor(session))
  } catch {
    // Storage disabled: the preview just won't be recalled.
  }
}

/** Every directory above `path`, so the tree opens down to the restored file. */
export function ancestorDirs(path: string): string[] {
  const parts = path.split('/').slice(0, -1)
  return parts.map((_, i) => parts.slice(0, i + 1).join('/'))
}
