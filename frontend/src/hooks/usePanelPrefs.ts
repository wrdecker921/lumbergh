import { useCallback, useState } from 'react'

/** The session explorer's three states: a full sidebar, a thin dot rail, or gone. */
export type ExplorerMode = 'open' | 'collapsed' | 'hidden'

const EXPLORER_KEY = 'lumbergh:explorerMode'
// What "show" restores to after the Sessions button hid the explorer.
const EXPLORER_SHOWN_KEY = 'lumbergh:explorerShownMode'
const FILES_HIDDEN_KEY = 'lumbergh:filesHidden'

function read(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function write(key: string, value: string) {
  try {
    localStorage.setItem(key, value)
  } catch {
    // Storage disabled: the preference just won't survive a reload.
  }
}

function readMode(raw: string | null, fallback: ExplorerMode): ExplorerMode {
  return raw === 'open' || raw === 'collapsed' || raw === 'hidden' ? raw : fallback
}

/** Per-browser view prefs for the session page's side panels, kept in localStorage
 * alongside the split widths and focus mode. Left (explorer) and right (files/git
 * panel) hide independently; focus mode (useFocusMode) hides both on top of this. */
export function usePanelPrefs() {
  const [explorerMode, setExplorerModeState] = useState<ExplorerMode>(() =>
    readMode(read(EXPLORER_KEY), 'open')
  )
  const [filesHidden, setFilesHiddenState] = useState(() => read(FILES_HIDDEN_KEY) === 'true')

  const setExplorerMode = useCallback((mode: ExplorerMode) => {
    setExplorerModeState(mode)
    write(EXPLORER_KEY, mode)
    if (mode !== 'hidden') write(EXPLORER_SHOWN_KEY, mode)
  }, [])

  const toggleExplorer = useCallback(() => {
    setExplorerMode(
      explorerMode === 'hidden'
        ? readMode(read(EXPLORER_SHOWN_KEY), 'open') === 'collapsed'
          ? 'collapsed'
          : 'open'
        : 'hidden'
    )
  }, [explorerMode, setExplorerMode])

  const toggleFiles = useCallback(() => {
    setFilesHiddenState((prev) => {
      write(FILES_HIDDEN_KEY, String(!prev))
      return !prev
    })
  }, [])

  return { explorerMode, setExplorerMode, toggleExplorer, filesHidden, toggleFiles }
}
