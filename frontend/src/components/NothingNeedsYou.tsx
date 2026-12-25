import { useEffect, useState } from 'react'
import { NOTHING_NEEDS_YOU } from '../hooks/useSessionSwitchKeys'

/** The short "Nothing needs you" note shown when Alt+Up / Alt+Down find no session that
 * needs you. */
export default function NothingNeedsYou() {
  const [shown, setShown] = useState(false)

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined
    const show = () => {
      setShown(true)
      clearTimeout(timer)
      timer = setTimeout(() => setShown(false), 1500)
    }
    window.addEventListener(NOTHING_NEEDS_YOU, show)
    return () => {
      clearTimeout(timer)
      window.removeEventListener(NOTHING_NEEDS_YOU, show)
    }
  }, [])

  if (!shown) return null
  return (
    <div
      role="status"
      data-testid="nothing-needs-you"
      className="fixed top-3 left-1/2 -translate-x-1/2 z-50 px-3 py-1.5 rounded bg-bg-elevated border border-border-default text-sm text-text-secondary shadow"
    >
      Nothing needs you
    </div>
  )
}
