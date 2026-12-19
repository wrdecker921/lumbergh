/** Todos the gripe flow keeps (local/friction/lb-gripe-land): one per gripe, its status in
 * the text's prefix, its ticket in the description. */
export type GripeGroup = 'needs' | 'feature' | 'queued' | 'working' | 'waiting' | 'ready' | 'look'

const PREFIXES: [string, GripeGroup][] = [
  ['Gripe, needs Billy', 'needs'],
  ['Feature [', 'feature'],
  ['Waiting to start', 'queued'],
  ['Working on gripe', 'working'],
  ['Waiting to be tested', 'waiting'],
  ['Ready to try', 'ready'],
  ['Needs a look', 'look'],
  // Ticked ones (kept, shipped, dropped) sit with the other done todos.
]
export const GROUP_TITLE: Record<GripeGroup, string> = {
  needs: 'Gripes: needs Billy',
  feature: 'Gripes: features',
  queued: 'Gripes: waiting to start',
  working: 'Gripes: working',
  waiting: 'Gripes: waiting to be tested',
  ready: 'Gripes: ready to try on dev',
  look: 'Gripes: needs a look',
}
const ORDER: GripeGroup[] = ['needs', 'feature', 'queued', 'working', 'waiting', 'ready', 'look']
const TICKET = /tickets\/([0-9]{8}-[0-9]{6}-[0-9a-f]{4})\.md/

type Row = { text: string; done: boolean; description?: string | null }

export function gripeId(todo: Row): string | null {
  return TICKET.exec(todo.description ?? '')?.[1] ?? null
}

export function gripeGroup(todo: Row): GripeGroup | null {
  if (!gripeId(todo)) return null
  return PREFIXES.find(([p]) => todo.text.startsWith(p))?.[1] ?? null
}

/** Unfinished todos first, gripes after the others and in their status order, done last.
 * Stable within each part. */
export function arrangeTodos<T extends Row>(todos: T[]): T[] {
  const rank = (t: T) => {
    if (t.done) return 10
    const g = gripeGroup(t)
    return g ? 1 + ORDER.indexOf(g) : 0
  }
  return todos
    .map((t, i) => [t, i] as const)
    .sort((a, b) => rank(a[0]) - rank(b[0]) || a[1] - b[1])
    .map(([t]) => t)
}

/** The flow writes this line while any of the gripe's work is merged into dev. */
const IN_DEV = /^In dev: yes/m

/** For a todo row in the list: the gripe heading to draw above it (first of its group),
 * and the gripe id to offer Undo for (ready to try, or anything still in dev). */
export function gripeRow(
  todo: Row,
  prev: Row | null,
  here: boolean
): { heading: GripeGroup | null; undoId: string | null } {
  if (!here) return { heading: null, undoId: null } // no gripe flow on this machine: a plain todo
  const group = todo.done ? null : gripeGroup(todo)
  const first = group !== null && (!prev || prev.done || gripeGroup(prev) !== group)
  const inDev = group === 'ready' || (group !== null && IN_DEV.test(todo.description ?? ''))
  return { heading: first ? group : null, undoId: inDev ? gripeId(todo) : null }
}
