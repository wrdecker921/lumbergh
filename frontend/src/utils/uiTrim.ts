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
  /** Upstream's header "Done" (close a worktree sub-session and force-remove its tree).
   * Billy prefers reaping or deleting sessions himself. */
  doneButton: false,
  /** The Conv/Term switch (and its Alt+V shortcut). Off means the terminal view only:
   * a stored 'conv' preference is ignored so nobody is stranded in the feed without
   * the button that leads back. */
  viewToggle: false,
  /** "Zed" (open in desktop editor) in the Files panel. Desktop only regardless:
   * it opens the editor on the machine running Lumbergh, not on the phone. */
  editorButton: true,
  /** Light "Restart Claude" next to Reset (exit + resume, other windows untouched). */
  restartClaudeButton: true,
  /** Manual "Fit"; the terminal already refits itself on every resize. */
  fitButton: true,
  /** Phone hot keys in the "…" row (↑/↓, ^C/^D, 1/2/3/4/yes) on non-touch devices.
   * Phones and tablets always get them -- they have no keyboard for these. */
  phoneKeysOnDesktop: false,
}

/** Right-panel tabs hidden on top of the per-session tab settings. */
export const HIDDEN_PANELS = new Set<string>(['todos', 'prompts', 'shared'])
