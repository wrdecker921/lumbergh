/** The session explorer's width in px, remembered per browser like the other view
 * prefs. Clamped so the sidebar can neither vanish nor swallow the terminal. */
export const EXPLORER_WIDTH_KEY = 'lumbergh:explorerWidth'
export const EXPLORER_WIDTH_DEFAULT = 240
export const EXPLORER_WIDTH_MIN = 180
export const EXPLORER_WIDTH_MAX = 480

export function clampExplorerWidth(px: number): number {
  if (!Number.isFinite(px)) return EXPLORER_WIDTH_DEFAULT
  return Math.round(Math.min(EXPLORER_WIDTH_MAX, Math.max(EXPLORER_WIDTH_MIN, px)))
}

export function readExplorerWidth(): number {
  try {
    const raw = localStorage.getItem(EXPLORER_WIDTH_KEY)
    return raw === null ? EXPLORER_WIDTH_DEFAULT : clampExplorerWidth(parseFloat(raw))
  } catch {
    return EXPLORER_WIDTH_DEFAULT
  }
}

export function writeExplorerWidth(px: number) {
  try {
    localStorage.setItem(EXPLORER_WIDTH_KEY, String(clampExplorerWidth(px)))
  } catch {
    // Storage disabled: the width just won't survive a reload.
  }
}
