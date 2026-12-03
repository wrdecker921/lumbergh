import { useCallback, useMemo } from 'react'
import SessionExplorer from '../components/SessionExplorer'
import PanelToggles from '../components/PanelToggles'
import type { FocusTarget } from '../utils/focusMode'
import { usePanelPrefs } from './usePanelPrefs'

interface Args {
  sessionName: string | undefined
  isDesktop: boolean
  focus: FocusTarget
  setFocus: (f: FocusTarget) => void
  toggleMain: () => void
  /** paneLayout's collapse: focus / maximize decide first, the Files toggle after. */
  collapse: 'left' | 'right' | null
  terminalMaximized: boolean
}

/** The session page's left explorer and right panel, hidden independently, with
 * focus mode ('main') hiding both on top. The right side hides through
 * ResizablePanes' own collapse so the terminal never moves in the tree. */
export function useSessionPanels({
  sessionName,
  isDesktop,
  focus,
  setFocus,
  toggleMain,
  collapse,
  terminalMaximized,
}: Args) {
  const { explorerMode, setExplorerMode, toggleExplorer, filesHidden, toggleFiles } =
    usePanelPrefs()

  const paneCollapse = collapse ?? (filesHidden ? 'right' : null)
  // A maximized panel or focus mode owns the viewport, so the explorer steps aside.
  const explorerShown = isDesktop && explorerMode !== 'hidden' && focus === 'none'
  const filesShown = paneCollapse !== 'right' || terminalMaximized

  // From focus mode, Sessions/Files mean "show me that side", not "flip a pref I
  // can't see": leave focus and make sure the side is on.
  const onSessions = useCallback(() => {
    if (focus === 'none') return toggleExplorer()
    setFocus('none')
    if (explorerMode === 'hidden') toggleExplorer()
  }, [focus, setFocus, explorerMode, toggleExplorer])

  const onFiles = useCallback(() => {
    if (focus === 'none') return toggleFiles()
    setFocus('none')
    if (filesHidden) toggleFiles()
  }, [focus, setFocus, filesHidden, toggleFiles])

  // Memoized: Terminal is memo()'d and this rides through it to the header.
  const headerControls = useMemo(
    () =>
      isDesktop ? (
        <PanelToggles
          sessions={explorerShown}
          files={filesShown}
          focused={focus === 'main'}
          onSessions={onSessions}
          onFiles={onFiles}
          onFocus={toggleMain}
        />
      ) : undefined,
    [isDesktop, explorerShown, filesShown, focus, onSessions, onFiles, toggleMain]
  )

  const explorer =
    explorerShown && sessionName ? (
      <SessionExplorer
        currentSessionName={sessionName}
        mode={explorerMode === 'collapsed' ? 'collapsed' : 'open'}
        onModeChange={setExplorerMode}
      />
    ) : null

  return {
    paneCollapse,
    /** The right panel is on screen (split or maximized). */
    rightPanelVisible: paneCollapse !== 'right' && !terminalMaximized,
    /** The header may carry its dot row: the explorer replaces it on desktop. */
    headerDotsAllowed: isDesktop && !explorerShown,
    headerControls,
    explorer,
  }
}
