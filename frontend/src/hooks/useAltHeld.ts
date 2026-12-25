import { useEffect, useState } from 'react'
import { digitSlot } from '../utils/sessionNumbers'

/** True while Alt alone has been held for `delayMs`, so a quick Alt+Left shows nothing.
 * Any other key pressed with it, letting go of Alt, or the window losing focus hides it
 * again. Listens in the capture phase so the terminal cannot swallow the Alt press. */
export function useAltHeld(delayMs = 300): boolean {
  const [held, setHeld] = useState(false)

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined
    const reset = () => {
      clearTimeout(timer)
      timer = undefined
      setHeld(false)
    }
    const onDown = (e: KeyboardEvent) => {
      if (e.key === 'Alt' && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
        if (!e.repeat) {
          clearTimeout(timer)
          timer = setTimeout(() => setHeld(true), delayMs)
        }
        return
      }
      // Another key with Alt: a chord, not a look at the numbers. Keep them up only for
      // a digit, which is the jump they are there for.
      if (digitSlot(e.code, e.key) === null) reset()
    }
    const onUp = (e: KeyboardEvent) => {
      if (e.key === 'Alt') reset()
    }
    window.addEventListener('keydown', onDown, true)
    window.addEventListener('keyup', onUp, true)
    window.addEventListener('blur', reset)
    return () => {
      clearTimeout(timer)
      window.removeEventListener('keydown', onDown, true)
      window.removeEventListener('keyup', onUp, true)
      window.removeEventListener('blur', reset)
    }
  }, [delayMs])

  return held
}
