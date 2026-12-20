import { useCallback, useEffect, useMemo, useState } from 'react'
import { getApiBase } from '../config'
import { enc, getJson } from '../utils/reviewApi'

/** One queued PR, as the backend's queue (lumbergh.review_queue) reports it. */
export interface QueueItem {
  number: number
  title: string
  state: 'queued' | 'first_pass' | 'opinion' | 'asking' | 'ready' | 'failed'
  /** Why it waits, stopped or failed. */
  note: string | null
  /** The second opinion's own session, once it has one. */
  session: string | null
}

export interface PrQueue {
  items: Map<number, QueueItem>
  ticked: Set<number>
  toggle: (n: number) => void
  add: (prs: { number: number; title: string; run_checks: boolean }[]) => Promise<void>
  adding: boolean
  act: (n: number, action: 'retry' | 'done') => Promise<void>
  open?: (session: string) => void
  problem: string | null
}

export const POLL_MS = 5000
const MOVING = new Set<QueueItem['state']>(['queued', 'first_pass', 'opinion'])

/** The repo's PR queue. Asks the server once when the tab opens, then every few seconds
 * only while a queued PR is still moving and the page is in view. */
export function usePrQueue(session: string, open?: (session: string) => void): PrQueue {
  const url = `${getApiBase()}/sessions/${enc(session)}/prs/queue`
  const [list, setList] = useState<QueueItem[]>([])
  const [ticked, setTicked] = useState<Set<number>>(new Set())
  const [adding, setAdding] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  const take = useCallback((d: Record<string, unknown>) => {
    if (Array.isArray(d.items)) setList(d.items as QueueItem[])
  }, [])

  useEffect(() => {
    let gone = false
    void getJson(url).then((d) => !gone && take(d))
    return () => {
      gone = true
    }
  }, [url, take])

  const moving = list.some((i) => MOVING.has(i.state))
  useEffect(() => {
    if (!moving) return
    let gone = false
    const look = () => {
      if (!document.hidden) void getJson(url).then((d) => !gone && take(d))
    }
    const timer = setInterval(look, POLL_MS)
    return () => {
      gone = true
      clearInterval(timer)
    }
  }, [moving, url, take])

  const toggle = useCallback((n: number) => {
    setTicked((old) => {
      const next = new Set(old)
      if (!next.delete(n)) next.add(n)
      return next
    })
  }, [])

  const add: PrQueue['add'] = async (prs) => {
    setAdding(true)
    setProblem(null)
    const d = await getJson(url, { prs })
    setAdding(false)
    take(d)
    const why = d.detail ?? d.problem
    if (typeof why === 'string') setProblem(why)
    if (Array.isArray(d.items)) {
      const queued = new Set((d.items as QueueItem[]).map((i) => i.number))
      setTicked((old) => new Set([...old].filter((n) => !queued.has(n))))
    }
  }

  const act: PrQueue['act'] = async (n, action) => {
    setProblem(null)
    const d = await getJson(`${url}/${n}/${action}`, {})
    if (typeof d.detail === 'string') setProblem(d.detail)
    take(d)
  }

  const items = useMemo(() => new Map(list.map((i) => [i.number, i])), [list])
  return { items, ticked, toggle, add, adding, act, open, problem }
}
