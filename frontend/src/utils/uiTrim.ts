/** Controls this fork hides from the UI. The features themselves (endpoints,
 * handlers, keyboard shortcuts) stay in place; flip a flag to true to bring a
 * control back. */
export const SHOWN_CONTROLS = {
  /** Header "Esc" stop button. Still shown on touch devices, which have no Escape key. */
  escButton: false,
  /** Header eraser: sends /clear. */
  clearButton: false,
  /** "Mode" (Shift+Tab plan/accept-edits toggle). */
  modeButton: false,
  quickWorktreeButton: false,
  newSessionButton: false,
  forkButton: false,
  /** Manual "Fit"; the terminal already refits itself on every resize. */
  fitButton: true,
}

/** Right-panel tabs hidden on top of the per-session tab settings. */
export const HIDDEN_PANELS = new Set<string>(['todos', 'prompts', 'shared'])
