import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { useLocation } from 'react-router-dom'
import { getApiBase } from '../config'

/** How often the header's count is looked up again, while the page is on screen. */
const COUNT_MS = 30_000
/** The server did not answer (it is restarting): ask again soon, a few times. */
const RETRY_MS = 4000
const RETRIES = 10

interface Gripes {
  /** This machine has the gripe button. */
  enabled: boolean
  /** Gripes are filed and worked on here, so there is a list to show. */
  local: boolean
  /** How many wait for him: needs you, ready to try, needs a look. */
  count: number
  /** Gripes still on this machine, to be sent when the desktop answers. */
  pending: number
  /** Why the desktop turned one down lately, if it did. */
  refused: string | null
  open: boolean
  setOpen: (open: boolean) => void
  /** Ask again, after sending one. */
  look: () => void
  setCount: (count: number) => void
}

const nothing = () => {}
const GripesContext = createContext<Gripes>({
  enabled: false,
  local: false,
  count: 0,
  pending: 0,
  refused: null,
  open: false,
  setOpen: nothing,
  look: nothing,
  setCount: nothing,
})

/** One small request for the whole app (the megaphone, the Gripes button and its count), and
 * whether the gripes panel is open, kept while he moves between pages. */
export function GripesProvider({ children }: { children: ReactNode }) {
  const [enabled, setEnabled] = useState(false)
  const [local, setLocal] = useState(false)
  const [count, setCount] = useState(0)
  const [pending, setPending] = useState(0)
  const [refused, setRefused] = useState<string | null>(null)
  const { search, key } = useLocation()
  // Links to the Gripes tab from when it was one: they open the panel, once per visit.
  const asked = new URLSearchParams(search).get('tab')?.toLowerCase() === 'gripes'
  const [open, setOpenState] = useState(asked)
  const [seen, setSeen] = useState(key)
  if (key !== seen) {
    setSeen(key)
    if (asked) setOpenState(true)
  }

  const look = useCallback(
    () =>
      fetch(`${getApiBase()}/gripe`)
        .then(async (r) => {
          if (r.status >= 500) return false // no answer, rather than "not here"
          const d = r.ok ? await r.json() : null
          setEnabled(Boolean(d?.enabled))
          setLocal(Boolean(d?.local))
          setCount(typeof d?.needs === 'number' ? d.needs : 0)
          setPending(typeof d?.pending === 'number' ? d.pending : 0)
          setRefused(typeof d?.refused === 'string' ? d.refused : null)
          return true
        })
        .catch(() => false),
    []
  )

  useEffect(() => {
    let timer = 0
    let left = RETRIES
    const ask = () =>
      void look().then((answered) => {
        if (!answered && left-- > 0) timer = window.setTimeout(ask, RETRY_MS)
      })
    ask()
    return () => {
      left = 0
      window.clearTimeout(timer)
    }
  }, [look])

  useEffect(() => {
    // The open panel keeps the count itself; elsewhere only what waits can change.
    if ((!local && pending === 0) || open) return
    const again = () => {
      if (document.visibilityState === 'visible') void look()
    }
    const timer = window.setInterval(again, COUNT_MS)
    document.addEventListener('visibilitychange', again)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', again)
    }
  }, [local, open, look, pending])

  const value = useMemo(
    () => ({
      enabled,
      local,
      count,
      pending,
      refused,
      open: open && local,
      setOpen: setOpenState,
      look: () => void look(),
      setCount,
    }),
    [enabled, local, count, pending, refused, open, look]
  )
  return <GripesContext.Provider value={value}>{children}</GripesContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export const useGripes = () => useContext(GripesContext)
