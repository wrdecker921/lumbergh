import { useEffect } from 'react'
import { useNavigate, useLocation } from 'react-router-dom'
import { getApiBase } from '../config'
import { useIsDesktop } from './useMediaQuery'
import { parseSessionsPayload } from '../utils/sessionStatus'
import {
  orderSessionsForNavigator,
  adjacentSessionName,
  nextAskingSessionName,
} from '../utils/sessionOrder'
import { digitSlot, shownSessionOrder } from '../utils/sessionNumbers'

/** Said on window when Alt+Up / Alt+Down found nothing that needs you (NothingNeedsYou
 * shows it as a short note). */
export const NOTHING_NEEDS_YOU = 'lumbergh:nothing-needs-you'

// Inputs that take typing; a checkbox or button with focus does not count.
const NON_TEXT_INPUTS = new Set([
  'checkbox',
  'radio',
  'button',
  'submit',
  'reset',
  'range',
  'color',
  'file',
  'image',
])

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false
  if (target.classList.contains('xterm-helper-textarea')) return false
  if (target instanceof HTMLInputElement) return !NON_TEXT_INPUTS.has(target.type)
  return !!target.closest(
    'textarea, select, [contenteditable=""], [contenteditable="true"], [contenteditable="plaintext-only"]'
  )
}

const isMac = () => /mac/i.test(navigator.platform) || /mac/i.test(navigator.userAgent)

/** Alt+Left / Alt+Right step to the session beside this one in the sidebar's order, and
 * Alt+Down / Alt+Up to the next or previous one that needs you (stuck, or asking), and
 * Alt+1 .. Alt+9, Alt+0 to the first ten rows the sidebar shows (sessionNumbers.ts), from
 * anywhere on a session page -- including while the terminal holds focus, which
 * Terminal.tsx arranges by letting these chords through to this window listener.
 *
 * Claiming Alt+Left / Alt+Right costs browser Back/Forward on the session pages; the
 * in-app back affordances stay available. */
export function useSessionSwitchKeys(currentSessionName: string | undefined) {
  const isDesktop = useIsDesktop()
  const navigate = useNavigate()
  const location = useLocation()

  useEffect(() => {
    if (!isDesktop || !currentSessionName) return
    const routeSuffix = location.pathname.endsWith('/term') ? '/term' : ''
    const steps: Record<string, ['adjacent' | 'asking', 'prev' | 'next']> = {
      ArrowLeft: ['adjacent', 'prev'],
      ArrowRight: ['adjacent', 'next'],
      ArrowUp: ['asking', 'prev'],
      ArrowDown: ['asking', 'next'],
    }

    // Only the latest key press may move: a slow lookup for an earlier one, or one that
    // a dialog opened during, is dropped.
    let latest = 0
    const go = (target: string | null | undefined, press: number) => {
      if (press !== latest || document.querySelector('[aria-modal="true"]')) return
      if (target && target !== currentSessionName) navigate(`/session/${target}${routeSuffix}`)
    }
    const fetchOrdered = async () => {
      const res = await fetch(`${getApiBase()}/sessions`)
      return res.ok ? orderSessionsForNavigator(parseSessionsPayload(await res.json())) : null
    }
    const jumpToSlot = async (slot: number, press: number) => {
      const shown = shownSessionOrder()
      if (shown) return go(shown[slot], press)
      go((await fetchOrdered())?.[slot]?.name, press)
    }
    const step = async (
      [kind, direction]: ['adjacent' | 'asking', 'prev' | 'next'],
      press: number
    ) => {
      const ordered = await fetchOrdered()
      if (!ordered || press !== latest) return
      const target =
        kind === 'adjacent'
          ? adjacentSessionName(ordered, currentSessionName, direction)
          : nextAskingSessionName(ordered, currentSessionName, direction)
      if (target) go(target, press)
      else if (kind === 'asking') window.dispatchEvent(new Event(NOTHING_NEEDS_YOU))
    }

    const onKeyDown = (e: KeyboardEvent) => {
      // The same chords terminalChords.ts lets through xterm: Alt+arrow (Meta allowed, as
      // before), Alt+digit (Alt alone).
      if (!e.altKey || e.ctrlKey || e.shiftKey) return
      const slot = e.metaKey ? null : digitSlot(e.code, e.key)
      const arrow = steps[e.key]
      if (slot === null && !arrow) return
      // Typing in a field never switches (the field's text would be lost), and the field
      // keeps what it uses the key for: on macOS Option+arrow moves by word and
      // Option+digit types a character; Alt+Down opens a dropdown. Elsewhere Alt+Left/Right
      // and Alt+digit are still kept from the browser, so Back or a tab switch cannot
      // throw the text away either. The terminal's own hidden textarea does not count.
      if (isTypingTarget(e.target)) {
        const browserTakes =
          e.code.startsWith('Digit') || e.key === 'ArrowLeft' || e.key === 'ArrowRight'
        if (!isMac() && browserTakes) e.preventDefault()
        return
      }
      // Synchronously: preventDefault is what keeps Alt+digit from the browser's own tab
      // switching.
      e.preventDefault()
      // Not from under an open dialog: Done, the gripe form and the rest belong to this
      // session, and would carry over to the next.
      if (document.querySelector('[aria-modal="true"]')) return
      const press = ++latest
      const run = slot !== null ? jumpToSlot(slot, press) : step(arrow, press)
      run.catch(() => {
        // Ignore fetch errors
      })
    }

    window.addEventListener('keydown', onKeyDown)
    return () => {
      // Leaving the page (a click, another key's move) drops any lookup still on its way.
      latest++
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [currentSessionName, isDesktop, location.pathname, navigate])
}
