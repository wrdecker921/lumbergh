import type { SessionBase } from './sessionStatus'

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
    const key = `${e.from ?? ''}>${e.to}`
    const prev = latest.get(key)
    if (!prev || e.at > prev.at) latest.set(key, e)
  }

  const marks = new Map<string, CommMark[]>()
  const add = (name: string, mark: CommMark) => marks.set(name, [...(marks.get(name) ?? []), mark])
  for (const e of latest.values()) {
    const age = nowMs / 1000 - e.at
    const working = byName.get(e.to)?.idleState === 'working'
    if (age > MAX_SECS || (age > FRESH_SECS && !working)) continue
    add(e.to, { dir: 'in', peer: e.from, at: e.at })
    if (e.from && byName.has(e.from)) add(e.from, { dir: 'out', peer: e.to, at: e.at })
  }
  return marks
}
