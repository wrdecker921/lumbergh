import { runIdOf } from '../work/feed'
import type { SessionBase } from './sessionStatus'

/** Who a send is from, as shown: a review's hand-back comes from "rev:<run id>", which
 * means nothing to a reader, so it is "reviewer", and every run's hand-back to one
 * session counts as the same sender. */
function senderOf(from: string | null): string | null {
  return runIdOf(from) ? 'reviewer' : from
}

/** One prompt the backend recorded (GET /api/comms): `from` is the session that
 * named itself as sender (`as_session`, which lb-send fills from its tmux session),
 * `at` is epoch seconds. */
export interface CommEntry {
  from: string | null
  to: string
  at: number
}

export interface CommMark {
  /** 'out': this session sent; 'in': this session received. */
  dir: 'out' | 'in'
  peer: string | null
  at: number
  /** Which conversation this is, as an index into the arrow palette: both ends of
   * one sender→receiver pair share it, so you can match a → to its ←. */
  pair: number
}

/** How long a send stays marked with no other signal, and the cap even while the
 * receiver is still working on it. */
const FRESH_SECS = 60
const MAX_SECS = 30 * 60

/** The arrows to draw per session name: a send stays marked for a minute, or for as
 * long as the receiver is still working on it (up to half an hour). The newest
 * send per sender→receiver pair wins. */
export function commMarks(
  entries: CommEntry[],
  sessions: SessionBase[],
  nowMs: number
): Map<string, CommMark[]> {
  const byName = new Map(sessions.map((s) => [s.name, s]))
  const latest = new Map<string, CommEntry>()
  for (const e of entries) {
    const key = `${senderOf(e.from) ?? ''}>${e.to}`
    const prev = latest.get(key)
    if (!prev || e.at > prev.at) latest.set(key, e)
  }

  const active = [...latest.values()].filter((e) => {
    const age = nowMs / 1000 - e.at
    const working = byName.get(e.to)?.idleState === 'working'
    return age <= MAX_SECS && (age <= FRESH_SECS || working)
  })
  // Oldest live conversation gets the first colour, so a lone exchange is always
  // the familiar blue and colours don't reshuffle while a pair stays live.
  active.sort((a, b) => a.at - b.at)

  const marks = new Map<string, CommMark[]>()
  const add = (name: string, mark: CommMark) => marks.set(name, [...(marks.get(name) ?? []), mark])
  active.forEach((e, pair) => {
    add(e.to, { dir: 'in', peer: senderOf(e.from), at: e.at, pair })
    if (e.from && !runIdOf(e.from) && byName.has(e.from)) {
      add(e.from, { dir: 'out', peer: e.to, at: e.at, pair })
    }
  })
  return marks
}
