import type { SessionBase } from './sessionStatus'
import { resolveWorkerParent, sessionIsAsking } from './sessionStatus'
import type { SessionKind } from './sessionKind'
import { SESSION_KINDS, storedKindOf } from './sessionKind'

const BILL_NAME = 'bill'

const byName = (a: SessionBase, b: SessionBase) => a.name.localeCompare(b.name)

export interface NavigatorGroups<T extends SessionBase = SessionBase> {
  bill: T | null
  starred: T[]
  rest: T[]
}

/** The switcher's three runs of bubbles: Bill, starred sessions, then the rest.
 * A worker trails immediately behind its parent inside whichever run the parent
 * landed in, so a sub-session never drifts away from the session that spawned it.
 * A worker with no parent on screen stands on its own as a top-level session. */
export function navigatorGroups<T extends SessionBase>(sessions: T[]): NavigatorGroups<T> {
  const active = sessions.filter((s) => s.alive && !s.paused)
  const peers = active.filter((s) => s.name !== BILL_NAME)
  const present = new Set(peers.map((s) => s.name))

  const workersByParent = new Map<string, T[]>()
  for (const s of peers) {
    const parent = resolveWorkerParent(s, peers, present)
    if (!parent) continue
    const list = workersByParent.get(parent) ?? []
    list.push(s)
    workersByParent.set(parent, list)
  }
  for (const workers of workersByParent.values()) workers.sort(byName)

  const nested = new Set([...workersByParent.values()].flat().map((s) => s.name))
  const tops = peers.filter((s) => !nested.has(s.name))
  const withWorkers = (s: T) => [s, ...(workersByParent.get(s.name) ?? [])]

  return {
    bill: active.find((s) => s.name === BILL_NAME) ?? null,
    starred: tops
      .filter((s) => s.theOne)
      .sort(byName)
      .flatMap(withWorkers),
    rest: tops
      .filter((s) => !s.theOne)
      .sort(byName)
      .flatMap(withWorkers),
  }
}

/** The order the session switcher presents, flattened: the explorer sidebar's
 * visual order (kind groups, then starred/name order, each parent followed by its
 * nested sessions). The explorer and the Alt+Arrow bindings both read from here so
 * the keys always land on the row beside the current one. */
export function orderSessionsForNavigator<T extends SessionBase>(
  sessions: T[],
  kindOf: (s: T) => SessionKind = storedKindOf
): T[] {
  return explorerGroups(sessions, kindOf).flatMap((g) => g.rows.map((r) => r.session))
}

function dirname(path: string): string {
  const trimmed = path.replace(/\/+$/, '')
  const i = trimmed.lastIndexOf('/')
  return i <= 0 ? '/' : trimmed.slice(0, i)
}

/** The main-repo path a worktree checkout most likely belongs to, read off its
 * workdir alone: `<parent>/<repo>-worktrees/<x>`, `<parent>/<repo>.worktrees/<x>`,
 * `<repo>/.worktrees/<x>` and `<repo>/.claude/worktrees/<x>`. Null otherwise. */
export function worktreeRepoFromPath(workdir: string | null | undefined): string | null {
  if (!workdir) return null
  const container = dirname(workdir)
  const containerName = container.split('/').pop() ?? ''
  const sibling = containerName.match(/^(.+)[-.]worktrees$/)
  if (sibling) return `${dirname(container)}/${sibling[1]}`.replace(/^\/\//, '/')
  if (containerName === '.worktrees') return dirname(container)
  if (container.endsWith('/.claude/worktrees')) return dirname(dirname(container))
  return null
}

/** The explorer's parent for a session: the worker parent the dots use, else the
 * live session checked out in the repo this one is a worktree of (from the
 * backend's `worktreeParentRepo`, or failing that from the workdir's shape). */
export function resolveExplorerParent<T extends SessionBase>(
  session: T,
  peers: T[],
  present: Set<string>
): string | null {
  const worker = resolveWorkerParent(session, peers, present)
  if (worker) return worker
  const repos = [session.worktreeParentRepo, worktreeRepoFromPath(session.workdir)]
  for (const repo of repos) {
    if (!repo || repo === session.workdir) continue
    const owner = peers.find(
      (s) => s.name !== session.name && s.role !== 'worker' && s.workdir === repo
    )
    if (owner) return owner.name
  }
  return null
}

export interface ExplorerRow<T extends SessionBase = SessionBase> {
  session: T
  /** The session this row nests under, or null for a top-level row. */
  parent: string | null
}

export interface ExplorerGroup<T extends SessionBase = SessionBase> {
  kind: SessionKind
  rows: ExplorerRow<T>[]
}

/** Each nested session's parent, by name. One level only: a session whose would-be
 * parent is itself nested stands alone rather than hanging two deep. */
function explorerParents<T extends SessionBase>(peers: T[], present: Set<string>) {
  const parentOf = new Map<string, string>()
  for (const s of peers) {
    const parent = resolveExplorerParent(s, peers, present)
    if (parent && parent !== s.name) parentOf.set(s.name, parent)
  }
  for (const [child, parent] of [...parentOf]) {
    if (parentOf.has(parent)) parentOf.delete(child)
  }
  return parentOf
}

/** The explorer sidebar's layout: non-empty kind groups in SESSION_KINDS order.
 * Bill leads the Coordinator group. Inside a group, starred sessions come first,
 * then the rest, each name-sorted and each followed by the sessions nested under
 * it. Nesting is one level deep, and a nested session takes its parent's kind so
 * it never drifts away from it. */
export function explorerGroups<T extends SessionBase>(
  sessions: T[],
  kindOf: (s: T) => SessionKind = storedKindOf
): ExplorerGroup<T>[] {
  const active = sessions.filter((s) => s.alive && !s.paused)
  const bill = active.find((s) => s.name === BILL_NAME) ?? null
  const peers = active.filter((s) => s.name !== BILL_NAME)
  const present = new Set(peers.map((s) => s.name))

  const parentOf = explorerParents(peers, present)

  const children = new Map<string, T[]>()
  for (const s of peers) {
    const parent = parentOf.get(s.name)
    if (!parent) continue
    children.set(parent, [...(children.get(parent) ?? []), s])
  }
  for (const list of children.values()) list.sort(byName)

  const tops = peers.filter((s) => !parentOf.has(s.name))
  const ordered = [
    ...tops.filter((s) => s.theOne).sort(byName),
    ...tops.filter((s) => !s.theOne).sort(byName),
  ]

  const rowsByKind = new Map<SessionKind, ExplorerRow<T>[]>(SESSION_KINDS.map((k) => [k, []]))
  if (bill) rowsByKind.get('coordinator')!.push({ session: bill, parent: null })
  for (const top of ordered) {
    const rows = rowsByKind.get(kindOf(top)) ?? rowsByKind.get('code')!
    rows.push({ session: top, parent: null })
    for (const child of children.get(top.name) ?? [])
      rows.push({ session: child, parent: top.name })
  }

  return SESSION_KINDS.map((kind) => ({ kind, rows: rowsByKind.get(kind)! })).filter(
    (g) => g.rows.length > 0
  )
}

/** The session one step from `current`, wrapping at both ends. Null when there is
 * nowhere to go: fewer than two sessions, or `current` is no longer among them. */
export function adjacentSessionName(
  ordered: SessionBase[],
  current: string,
  direction: 'prev' | 'next'
): string | null {
  if (ordered.length < 2) return null
  const index = ordered.findIndex((s) => s.name === current)
  if (index === -1) return null
  const step = direction === 'next' ? 1 : ordered.length - 1
  return ordered[(index + step) % ordered.length].name
}

/** The next session after `current` (wrapping, `current` itself never) that is asking for
 * the user: stuck, or holding a question -- the sidebar's "Needs you". Null when none is. */
export function nextAskingSessionName(
  ordered: SessionBase[],
  current: string,
  direction: 'prev' | 'next'
): string | null {
  const n = ordered.length
  const start = ordered.findIndex((s) => s.name === current)
  for (let k = 1; k <= n; k++) {
    const i =
      start === -1
        ? direction === 'next'
          ? k - 1
          : n - k
        : (start + (direction === 'next' ? k : n - k)) % n
    const s = ordered[i]
    if (s.name !== current && sessionIsAsking(s)) return s.name
  }
  return null
}
