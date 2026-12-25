/** Alt+1 .. Alt+9 and Alt+0 jump to the first ten sessions the sidebar shows, in its order.
 *
 * The sidebar publishes the names it shows here (setShownSessionOrder) each time it
 * renders, so the numbers count only rows that are on screen: with "Needs you" on, only
 * those rows take a number. With no sidebar mounted (it is hidden, or this is a
 * terminal-only window) the keys fall back to the full sidebar order. */
let shown: string[] | null = null

export function setShownSessionOrder(names: string[] | null): void {
  shown = names
}

export function shownSessionOrder(): string[] | null {
  return shown
}

/** 0-based slot for a digit key, by physical key (event.code) so it works on any layout and
 * with macOS Option: Digit1 -> 0 .. Digit9 -> 8, Digit0 -> 9, and the same for the number
 * pad (Numpad1 ..), which Chrome also uses with Alt to switch tabs. Null for any other key. */
export function digitSlot(code: string, key?: string): number | null {
  // With NumLock off the pad sends arrows and PageUp under the same codes; those stay
  // what they say they are (Alt+pad-arrow then acts as Alt+arrow).
  if (code.startsWith('Numpad') && key !== undefined && !/^[0-9]$/.test(key)) return null
  const m = /^(?:Digit|Numpad)([0-9])$/.exec(code)
  if (!m) return null
  const d = Number(m[1])
  return d === 0 ? 9 : d - 1
}

/** The label shown beside the row in a slot: 1..9, then 0 for the tenth; none past it. */
export function slotLabel(index: number): string | null {
  if (index < 0 || index > 9) return null
  return index === 9 ? '0' : String(index + 1)
}
