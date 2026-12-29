import { digitSlot } from './sessionNumbers'

/** Chords that drive the app rather than reaching the shell: Alt+Left / Alt+Right (next
 * and previous session), Alt+Up / Alt+Down (the next one that needs you), Alt+1 .. Alt+0
 * (the first ten sidebar rows), Alt+Z, Alt+V, and Alt+G (the gripe form). xterm must
 * decline them so they bubble to the window listeners in useSessionSwitchKeys,
 * useFocusMode, useSessionView and GripeButton — and so they never reach tmux as escape
 * sequences (Alt+G would be the shell's rarely used glob-complete-word; Claude Code binds
 * nothing to it).
 *
 * Ctrl+[ is not one of them any more: in a terminal it is Escape, which stops Claude. */
export function isSessionCycleChord(event: KeyboardEvent): boolean {
  const arrows = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown']
  // Meta is allowed with Alt+arrow, as before; Ctrl and Shift are not, so Alt+Shift+arrow
  // and Ctrl+Alt+arrow still reach the shell and tmux (useSessionSwitchKeys ignores them).
  if (event.altKey && !event.ctrlKey && !event.shiftKey && arrows.includes(event.key)) return true
  // Physical key position, not event.key: on macOS Option+Z/V reports event.key as
  // 'Ω'/'√', which would make these chords dead. Trade-off: on Dvorak/AZERTY the
  // key labelled Z or V isn't the one that toggles.
  const altOnly = event.altKey && !event.ctrlKey && !event.metaKey
  if (altOnly && !event.shiftKey && digitSlot(event.code, event.key) !== null) return true
  if (altOnly && (event.code === 'KeyZ' || event.code === 'KeyV')) return true
  // Claimed always, also where no form can open (no gripe config, a phone-width page): then
  // Alt+G simply does nothing rather than reach the shell.
  return altOnly && !event.shiftKey && event.code === 'KeyG'
}

/** How long after Alt comes up a Windows Alt-code glyph is still expected. */
export const ALT_CODE_GRACE_MS = 300
/** Alt held this long after the last number-pad digit without a keyup (the window lost
 * focus, say) no longer counts, so a missed keyup cannot eat typing for good. */
const ALT_CODE_HELD_MAX_MS = 5000

let altCodeUntil = 0
let altCodeHeld = false

/** The browser runs on Windows, the one system that types Alt-code glyphs. */
export const onWindows = () =>
  typeof navigator !== 'undefined' &&
  (/win/i.test(navigator.platform) || /windows/i.test(navigator.userAgent))

/** Windows types the CP437 glyph for Alt + number-pad digits when Alt comes up: Alt+1 is
 * ☺, Alt+6 ♠, Alt+6 4 "@". Alt+Numpad digits are also session switches, and the glyph
 * arrives as its own character after the keydowns were claimed, with altKey false, so it
 * slips through isSessionCycleChord and lands in the prompt of the session switched to.
 * This marks the window in which that glyph is expected: from an Alt+Numpad digit until
 * ALT_CODE_GRACE_MS after Alt is released. Module-level, so it outlives the terminal
 * being remounted by the switch itself. Top-row digits never type a glyph and never mark. */
export function noteAltCodeKey(
  event: KeyboardEvent,
  now = Date.now(),
  windows = onWindows()
): void {
  if (!windows) return // only Windows types the glyph; elsewhere the next key is the user's
  if (event.type === 'keydown' && event.altKey && /^Numpad[0-9]$/.test(event.code)) {
    altCodeHeld = true
    altCodeUntil = now + ALT_CODE_HELD_MAX_MS
  } else if (event.type === 'keyup' && event.key === 'Alt' && altCodeHeld) {
    altCodeHeld = false
    altCodeUntil = now + ALT_CODE_GRACE_MS
  }
}

/** True for terminal input that is the Alt-code glyph of a session switch: one character
 * (not an escape sequence or a paste) while the mark is set. Consumes the mark, so only
 * the one glyph a hold produces is dropped. */
export function isAltCodeGlyph(data: string, now = Date.now()): boolean {
  if (now >= altCodeUntil || Array.from(data).length !== 1) return false
  if (data < ' ' || data === '\x7f') return false // Enter, Ctrl+C...: a key, never a glyph
  altCodeUntil = 0
  altCodeHeld = false
  return true
}

let altCodeWatching = false
/** Watch Alt-code keys on the window, once for the page's life (capture, so nothing
 * that stops propagation hides them). */
export function watchAltCodes(): void {
  if (altCodeWatching || typeof window === 'undefined') return
  altCodeWatching = true
  const note = (e: KeyboardEvent) => noteAltCodeKey(e)
  window.addEventListener('keydown', note, true)
  window.addEventListener('keyup', note, true)
}

/** Keys that should first take the pane out of tmux copy-mode, because copy-mode
 * would otherwise spend them on itself instead of passing them to the agent.
 *
 * Escape is the one that matters: with `mode-keys vi` tmux binds it to
 * clear-selection, so pressing it to stop a runaway agent only drops the
 * copy-mode selection and stays in the mode — the agent never sees it. */
export function exitsScrollMode(event: KeyboardEvent): boolean {
  if (event.type !== 'keydown') return false
  if (event.ctrlKey || event.metaKey || event.altKey) return false
  return event.key.length === 1 || event.key === 'Escape'
}

/** Ctrl+V (Cmd+V on macOS) as a paste rather than a literal `^V` byte.
 *
 * xterm.js sends `^V` by default and reserves paste for Ctrl+Shift+V, which keeps
 * vim's visual-block binding intact. That default also breaks every dictation and
 * clipboard-injection tool (Wispr Flow and friends): they paste by writing the OS
 * clipboard and simulating Ctrl+V, so the text silently never arrives.
 *
 * Declining the key here is what makes it work. A custom key handler that returns
 * false leaves `preventDefault()` uncalled, so the browser's own paste proceeds and
 * xterm's native `paste` listener inserts the text — with bracketed paste handled
 * for us, no clipboard-read permission, and no secure context needed (Lumbergh is
 * routinely served over plain http on a LAN).
 *
 * Alt is excluded so Ctrl+Alt+V still sends a literal `^V`, and Shift is excluded
 * because Ctrl+Shift+V is already xterm's own paste. */
export function isPasteChord(event: KeyboardEvent): boolean {
  if (event.type !== 'keydown') return false
  if (event.shiftKey || event.altKey) return false
  // Physical key position: on a non-QWERTY layout the key labelled V is not the
  // one the OS paste shortcut uses, and the OS shortcut is what we are matching.
  if (event.code !== 'KeyV') return false
  return event.ctrlKey !== event.metaKey
}
