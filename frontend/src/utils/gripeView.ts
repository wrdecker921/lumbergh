/** The Gripes view's rows and groups, from the gripe flow's records (GET /api/gripe/list). */

export interface GripeRecord {
  id: string
  title: string | null
  size: string | null
  /** new | feature | queued | working | waiting | ready_to_try | needs_a_look | kept | shipped | in_linear | dropped */
  status: string | null
  branch: string | null
  session: string | null
  summary: string | null
  how_to_check: string | null
  /** Why it needs a look, is held for Launch, or has not started yet. */
  why: string | null
  /** Some of its work is merged into dev (Undo takes it out). */
  in_dev: boolean
  /** The version that waits, maybe behind an earlier one in dev; `merge`: his Merge can take
   * it in, else it needs a hand. */
  second?: { merge: boolean; head: string } | null
  /** The version in dev (its commit). */
  version?: string | null
  /** "laptop" or "laptop-<name>" when another machine sent it. */
  sender?: string | null
  /** The new part of a note that also held a fix: the gripe it was split from. */
  split_from?: string | null
  /** His Merge is being tested. */
  merging?: boolean
  /** He kept the first version over a second one: the branch that one is still on. */
  left_out?: string | null
  created: number | null
  updated: number | null
  merged_at: number | null
  kept_at: number | null
  dropped_at?: number | null
  shipped_at: number | null
}

export type GripeGroupKey =
  | 'needs'
  | 'feature'
  | 'queued'
  | 'working'
  | 'waiting'
  | 'ready'
  | 'look'
  | 'kept'
  | 'shipped'
  | 'dropped'

export interface GripeGroup {
  key: GripeGroupKey
  title: string
  rows: GripeRecord[]
}

const TITLES: Record<GripeGroupKey, string> = {
  needs: 'Needs you',
  feature: 'Features',
  queued: 'Waiting to start',
  working: 'Working',
  waiting: 'Waiting to be tested',
  ready: 'Ready to try on dev',
  look: 'Needs a look',
  kept: 'In dev, waiting for your OK to ship',
  shipped: 'Shipped',
  dropped: 'Dropped',
}

const BY_STATUS: Record<string, GripeGroupKey> = {
  new: 'needs',
  feature: 'feature',
  queued: 'queued',
  working: 'working',
  waiting: 'waiting',
  ready_to_try: 'ready',
  needs_a_look: 'look',
  kept: 'kept',
  shipped: 'shipped',
  dropped: 'dropped',
}

/** Shipped and dropped gripes leave the list after this long, so it stays short. */
export const AGE_OUT_DAYS = 2
const DAY = 86_400

/** Your move: these groups are marked, and counted on the tab. */
export const YOUR_MOVE: ReadonlySet<GripeGroupKey> = new Set(['needs', 'ready', 'look'])

/** When it was shipped or dropped; null for one that stays in the list. */
function doneAt(key: GripeGroupKey, r: GripeRecord): number | null {
  if (key === 'shipped') return r.shipped_at ?? r.updated ?? 0
  if (key === 'dropped') return r.dropped_at ?? r.updated ?? 0
  return null
}

/** Grouped in the flow's order, each group oldest first so nothing sinks; shipped and
 * dropped ones age out. One sent to Linear is followed up there, so it is not listed.
 * Empty groups are left out. */
export function groupGripes(rows: GripeRecord[], nowSeconds: number): GripeGroup[] {
  const groups = new Map<GripeGroupKey, GripeRecord[]>()
  for (const r of rows) {
    if (r.status === 'in_linear') continue
    const key = BY_STATUS[r.status ?? ''] ?? 'look'
    const done = doneAt(key, r)
    if (done !== null && nowSeconds - done > AGE_OUT_DAYS * DAY) continue
    groups.set(key, [...(groups.get(key) ?? []), r])
  }
  const order = Object.keys(TITLES) as GripeGroupKey[]
  return order
    .filter((k) => groups.has(k))
    .map((k) => ({
      key: k,
      title: TITLES[k],
      rows: [...(groups.get(k) ?? [])].sort((a, b) => since(a) - since(b)),
    }))
}

/** When the row's current wait started: kept, merged, or filed. */
export function since(r: GripeRecord): number {
  if (r.status === 'kept') return r.kept_at ?? r.merged_at ?? r.created ?? 0
  if (r.status === 'shipped') return r.shipped_at ?? 0
  if (r.status === 'ready_to_try') return r.merged_at ?? r.created ?? 0
  return r.created ?? 0
}

/** "today", "3d": how long it has been waiting where it is. */
export function waited(seconds: number | null, nowSeconds: number): string {
  if (!seconds) return ''
  const days = Math.floor((nowSeconds - seconds) / DAY)
  return days < 1 ? 'today' : `${days}d`
}

export type GripeAction =
  | 'launch'
  | 'keep'
  | 'unkeep'
  | 'undo'
  | 'drop'
  | 'open'
  | 'linear'
  | 'merge'

/** One that needs a look: his Merge if a version waits for it, then what is in dev, if any. */
function actionsForHeld(r: GripeRecord): GripeAction[] {
  if (r.in_dev) return r.second ? ['merge', 'keep', 'undo', 'open'] : ['keep', 'undo', 'open']
  return r.second?.merge ? ['merge', 'drop', 'open'] : ['drop', 'open']
}

/** What each row offers, main action first. */
export function actionsFor(r: GripeRecord): GripeAction[] {
  switch (r.status) {
    case 'feature':
      return ['linear', 'launch', 'drop']
    case 'new':
    case 'queued':
      return ['launch', 'drop']
    case 'working':
    case 'waiting':
      return ['open', 'drop']
    case 'ready_to_try':
      return ['keep', 'undo', 'open']
    case 'needs_a_look':
      return actionsForHeld(r)
    case 'kept':
      return ['unkeep']
    case 'dropped':
      return ['unkeep']
    default:
      return []
  }
}

export const ACTION_LABEL: Record<GripeAction, string> = {
  launch: 'Launch',
  linear: 'Send to Linear',
  keep: 'Keep',
  unkeep: 'Un-keep',
  undo: 'Undo',
  drop: 'Drop',
  open: 'Open session',
  merge: 'Merge the second',
}

/** What to ask the server for. About a version that waits, it says which one this row showed:
 * refused if there is another by now. */
export function askFor(r: GripeRecord, a: GripeAction): { choice: string; body: object } {
  const body = r.second ? { head: r.second.head } : {}
  if (a === 'keep' && r.second) return { choice: 'keep_first', body }
  if (a === 'keep' && r.version) return { choice: a, body: { head: r.version } }
  return { choice: a, body: a === 'merge' ? body : {} }
}

/** What a button says on this row. */
export function labelFor(r: GripeRecord, a: GripeAction): string {
  if (a === 'unkeep' && r.status === 'dropped') return 'Bring back'
  if (a === 'keep' && r.second) return 'Keep the first'
  if (a === 'merge' && !r.in_dev) return 'Merge it'
  return ACTION_LABEL[a]
}
