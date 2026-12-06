import type { SessionBase } from './sessionStatus'
import { sessionIsAsking } from './sessionStatus'

export type SortKey = 'status' | 'name' | 'worked' | 'active'
export interface SortState {
  key: SortKey
  dir: 'asc' | 'desc'
}

type Sortable = SessionBase & {
  status?: string | null
  statusUpdatedAt?: string | null
  lastReplyAt?: string | null
  lastUsedAt?: string | null
  lastActivityAt?: string | null
}

/** Status order for sorting: what needs you first, then work in progress, then quiet. */
function statusRank(s: Sortable): number {
  if (!s.alive) return 6
  if (s.idleState === 'error') return 0
  if (sessionIsAsking(s)) return 1
  if (s.idleState === 'working') return 2
  if (s.idleState === 'idle' && s.unseen) return 3
  if (s.idleState === 'idle') return 4
  return 5
}

const time = (iso: string | null | undefined) => (iso ? Date.parse(iso) || 0 : 0)

/** When the session was last active: the later of when it was last opened and its last
 * hook-reported prompt or finished turn (sessions without hooks: last opened). */
export function lastActiveAt(s: {
  lastUsedAt?: string | null
  lastActivityAt?: string | null
}): string | null {
  const used = s.lastUsedAt ?? null
  const act = s.lastActivityAt ?? null
  if (!used || !act) return used ?? act
  return time(act) > time(used) ? act : used
}

/** Sort a group's rows by a column. Ascending means the natural reading: status
 * most-urgent first, names A-Z, and for times the most recent first. */
export function sortSessionRows<T extends { session: Sortable }>(
  rows: T[],
  sort: SortState,
  _now: number
): T[] {
  const cmp = (a: Sortable, b: Sortable): number => {
    switch (sort.key) {
      case 'status':
        return statusRank(a) - statusRank(b) || a.name.localeCompare(b.name)
      case 'name':
        return (a.displayName || a.name).localeCompare(b.displayName || b.name)
      case 'worked':
        return time(b.lastReplyAt ?? b.statusUpdatedAt) - time(a.lastReplyAt ?? a.statusUpdatedAt)
      case 'active':
        return time(lastActiveAt(b)) - time(lastActiveAt(a))
    }
  }
  const sign = sort.dir === 'asc' ? 1 : -1
  return [...rows].sort((x, y) => sign * cmp(x.session, y.session))
}
