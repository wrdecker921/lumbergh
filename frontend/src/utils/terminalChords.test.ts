import { describe, it, expect, vi } from 'vitest'
import {
  ALT_CODE_GRACE_MS,
  isSessionCycleChord,
  exitsScrollMode,
  isPasteChord,
  isAltCodeGlyph,
  noteAltCodeKey,
  onWindows,
} from './terminalChords'

const chord = (over: Partial<KeyboardEvent>) =>
  ({
    altKey: false,
    ctrlKey: false,
    metaKey: false,
    key: '',
    code: '',
    type: 'keydown',
    ...over,
  }) as KeyboardEvent

describe('isSessionCycleChord', () => {
  it('claims Alt+Z so zen mode toggles instead of tmux seeing \\x1bz', () => {
    expect(isSessionCycleChord(chord({ altKey: true, key: 'z', code: 'KeyZ' }))).toBe(true)
  })

  it('claims Option+Z on macOS, where the key character is not "z"', () => {
    expect(isSessionCycleChord(chord({ altKey: true, key: 'Ω', code: 'KeyZ' }))).toBe(true)
  })

  it('claims the session-switch chords: Alt+arrows and Alt+1 .. Alt+0', () => {
    for (const key of ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'])
      expect(isSessionCycleChord(chord({ altKey: true, key }))).toBe(true)
    for (const d of '1234567890')
      expect(isSessionCycleChord(chord({ altKey: true, key: d, code: `Digit${d}` }))).toBe(true)
    // The number pad too: Chrome switches tabs on Alt+Numpad9 as well.
    expect(isSessionCycleChord(chord({ altKey: true, key: '9', code: 'Numpad9' }))).toBe(true)
    // macOS Option+1 reports '¡'; the physical key is what counts.
    expect(isSessionCycleChord(chord({ altKey: true, key: '¡', code: 'Digit1' }))).toBe(true)
  })

  it('leaves Alt+Shift+arrow and Ctrl+Alt+arrow to the shell and tmux', () => {
    expect(isSessionCycleChord(chord({ altKey: true, shiftKey: true, key: 'ArrowLeft' }))).toBe(
      false
    )
    expect(isSessionCycleChord(chord({ altKey: true, ctrlKey: true, key: 'ArrowUp' }))).toBe(false)
  })

  it('leaves Alt+Shift+digit, a bare digit and Alt+K to the shell', () => {
    expect(
      isSessionCycleChord(chord({ altKey: true, shiftKey: true, key: '!', code: 'Digit1' }))
    ).toBe(false)
    expect(isSessionCycleChord(chord({ key: '1', code: 'Digit1' }))).toBe(false)
    expect(isSessionCycleChord(chord({ altKey: true, key: 'k', code: 'KeyK' }))).toBe(false)
  })

  it('leaves Ctrl+[ to the terminal, where it is Escape (it stops Claude)', () => {
    expect(isSessionCycleChord(chord({ ctrlKey: true, key: '[' }))).toBe(false)
    expect(isSessionCycleChord(chord({ ctrlKey: true, key: ']' }))).toBe(false)
  })

  it('lets a bare z and Ctrl+Z through to the shell', () => {
    expect(isSessionCycleChord(chord({ key: 'z' }))).toBe(false)
    expect(isSessionCycleChord(chord({ ctrlKey: true, key: 'z', code: 'KeyZ' }))).toBe(false)
  })

  it('lets Alt+Meta+Z through, so OS chords are not swallowed', () => {
    expect(
      isSessionCycleChord(chord({ altKey: true, metaKey: true, key: 'z', code: 'KeyZ' }))
    ).toBe(false)
  })

  it('claims Alt+Arrow even with Meta held, as it did before the move', () => {
    expect(isSessionCycleChord(chord({ altKey: true, metaKey: true, key: 'ArrowLeft' }))).toBe(true)
    expect(isSessionCycleChord(chord({ altKey: true, metaKey: true, key: 'ArrowRight' }))).toBe(
      true
    )
  })

  it('claims Alt+G so the gripe form opens and the session never sees \\x1bg', () => {
    expect(isSessionCycleChord(chord({ altKey: true, key: 'g', code: 'KeyG' }))).toBe(true)
    expect(isSessionCycleChord(chord({ altKey: true, key: '©', code: 'KeyG' }))).toBe(true)
    expect(
      isSessionCycleChord(chord({ altKey: true, shiftKey: true, key: 'G', code: 'KeyG' }))
    ).toBe(false)
    expect(
      isSessionCycleChord(chord({ ctrlKey: true, altKey: true, key: 'g', code: 'KeyG' }))
    ).toBe(false)
  })

  it('claims Alt+V so the view toggle fires instead of tmux seeing \\x1bv', () => {
    expect(isSessionCycleChord(chord({ altKey: true, key: 'v', code: 'KeyV' }))).toBe(true)
  })

  it('claims Option+V on macOS, where the key character is not "v"', () => {
    expect(isSessionCycleChord(chord({ altKey: true, key: '√', code: 'KeyV' }))).toBe(true)
  })

  it('lets a bare v and Ctrl+V through to the shell', () => {
    expect(isSessionCycleChord(chord({ key: 'v', code: 'KeyV' }))).toBe(false)
    expect(isSessionCycleChord(chord({ ctrlKey: true, key: 'v', code: 'KeyV' }))).toBe(false)
  })
})

describe('exitsScrollMode', () => {
  it('exits on a plain character, so typing lands in the shell', () => {
    expect(exitsScrollMode(chord({ type: 'keydown', key: 'a' }))).toBe(true)
  })

  it('exits on Escape, which tmux would otherwise spend on the copy-mode selection', () => {
    expect(exitsScrollMode(chord({ type: 'keydown', key: 'Escape' }))).toBe(true)
  })

  it('ignores keyup and keypress, so one press does not send two q', () => {
    expect(exitsScrollMode(chord({ type: 'keyup', key: 'Escape' }))).toBe(false)
    expect(exitsScrollMode(chord({ type: 'keypress', key: 'a' }))).toBe(false)
  })

  it('leaves the copy-mode navigation keys alone', () => {
    expect(exitsScrollMode(chord({ type: 'keydown', key: 'ArrowUp' }))).toBe(false)
    expect(exitsScrollMode(chord({ type: 'keydown', key: 'PageUp' }))).toBe(false)
  })

  it('leaves modified keys alone', () => {
    expect(exitsScrollMode(chord({ type: 'keydown', key: 'a', ctrlKey: true }))).toBe(false)
    expect(exitsScrollMode(chord({ type: 'keydown', key: 'Escape', altKey: true }))).toBe(false)
  })
})

describe('Ctrl+V as paste', () => {
  const key = (over: Partial<KeyboardEvent> = {}) => chord({ code: 'KeyV', key: 'v', ...over })

  it('claims Ctrl+V and Cmd+V so the browser pastes instead of sending ^V', () => {
    expect(isPasteChord(key({ ctrlKey: true }))).toBe(true)
    expect(isPasteChord(key({ metaKey: true }))).toBe(true)
  })

  it('leaves Ctrl+Shift+V to xterm, which already pastes on it', () => {
    expect(isPasteChord(key({ ctrlKey: true, shiftKey: true }))).toBe(false)
  })

  it('leaves Ctrl+Alt+V alone as the escape hatch for a literal ^V', () => {
    expect(isPasteChord(key({ ctrlKey: true, altKey: true }))).toBe(false)
  })

  it('ignores a bare V, and Ctrl+Cmd+V', () => {
    expect(isPasteChord(key())).toBe(false)
    expect(isPasteChord(key({ ctrlKey: true, metaKey: true }))).toBe(false)
  })

  it('only claims keydown, so keypress and keyup still pass through', () => {
    expect(isPasteChord(key({ ctrlKey: true, type: 'keyup' }))).toBe(false)
  })

  it('matches the physical V key, not the produced character', () => {
    expect(isPasteChord(chord({ code: 'KeyB', key: 'v', ctrlKey: true }))).toBe(false)
  })
})

describe('Alt-code glyphs after an Alt+Numpad session switch (Windows)', () => {
  // Each test starts far past the last one, so the module-level mark has expired.
  let t = 0
  const start = () => (t += 1_000_000)
  const altNumpad = (d: string, now: number, windows = true) =>
    noteAltCodeKey(chord({ altKey: true, key: d, code: `Numpad${d}` }), now, windows)
  const altUp = (now: number, windows = true) =>
    noteAltCodeKey(chord({ type: 'keyup', key: 'Alt' }), now, windows)

  it('never takes Enter or Ctrl+C for a glyph, even on Windows', () => {
    const t0 = start()
    altNumpad('0', t0)
    altUp(t0 + 20)
    expect(isAltCodeGlyph('\r', t0 + 40)).toBe(false)
    expect(isAltCodeGlyph('\x03', t0 + 50)).toBe(false)
    expect(isAltCodeGlyph('@', t0 + 60)).toBe(true) // the mark was not used up
  })

  it('knows Windows from the browser, and Mac and Linux are not it', () => {
    const at = (platform: string, userAgent: string) => {
      vi.stubGlobal('navigator', { platform, userAgent })
      return onWindows()
    }
    expect(at('Win32', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)')).toBe(true)
    expect(at('MacIntel', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)')).toBe(false)
    expect(at('Linux x86_64', 'Mozilla/5.0 (X11; Linux x86_64)')).toBe(false)
    vi.unstubAllGlobals()
  })

  it('never drops a key off Windows, which types no glyph (Linux, Mac)', () => {
    const t0 = start()
    altNumpad('6', t0, false)
    altUp(t0 + 50, false)
    // Enter right after the switch is the user's own key.
    expect(isAltCodeGlyph('\r', t0 + 60)).toBe(false)
  })

  it('drops the ☺ or "@" Windows types when Alt comes up after Alt+Numpad digits', () => {
    const t0 = start()
    altNumpad('6', t0)
    altNumpad('4', t0 + 50)
    altUp(t0 + 100)
    expect(isAltCodeGlyph('@', t0 + 120)).toBe(true)
    // Only the one glyph: the next character is the user's.
    expect(isAltCodeGlyph('a', t0 + 130)).toBe(false)
  })

  it('also drops a glyph that arrives before the Alt keyup is seen', () => {
    const t0 = start()
    altNumpad('1', t0)
    expect(isAltCodeGlyph('☺', t0 + 10)).toBe(true)
  })

  it('is not set by the top-row digits, which type no glyph', () => {
    const t0 = start()
    noteAltCodeKey(chord({ altKey: true, key: '1', code: 'Digit1' }), t0, true)
    altUp(t0 + 50)
    expect(isAltCodeGlyph('x', t0 + 60)).toBe(false)
  })

  it('expires shortly after Alt is released', () => {
    const t0 = start()
    altNumpad('6', t0)
    altUp(t0 + 50)
    expect(isAltCodeGlyph('♠', t0 + 50 + ALT_CODE_GRACE_MS)).toBe(false)
  })

  it('never drops an escape sequence or a paste', () => {
    const t0 = start()
    altNumpad('2', t0)
    altUp(t0 + 10)
    expect(isAltCodeGlyph('\x1b[A', t0 + 20)).toBe(false)
    expect(isAltCodeGlyph('hello', t0 + 20)).toBe(false)
  })

  it('does not stay set for good when the Alt keyup is never seen', () => {
    const t0 = start()
    altNumpad('3', t0)
    expect(isAltCodeGlyph('x', t0 + 10_000)).toBe(false)
  })
})
