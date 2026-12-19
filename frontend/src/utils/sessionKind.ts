import type { SessionBase } from './sessionStatus'

/** The explorer's groups, in the order they are drawn (and Alt+Arrow walks them). */
export type SessionKind = 'coordinator' | 'code' | 'research' | 'journal' | 'upkeep'

export const SESSION_KINDS: SessionKind[] = ['coordinator', 'code', 'research', 'journal', 'upkeep']

export const SESSION_KIND_LABELS: Record<SessionKind, string> = {
  coordinator: 'Coordinator',
  code: 'Code',
  research: 'Research',
  journal: 'Journal',
  upkeep: 'Upkeep',
}

/** Edit these to change how sessions are grouped. First match wins; anything that
 * matches nothing is 'code'. Each rule is tested against the session name and the
 * basename of its workdir (lower-cased). Frontend-only until the backend has a
 * kind field of its own. */
export const KIND_RULES: { kind: SessionKind; test: (text: string) => boolean }[] = [
  { kind: 'coordinator', test: (t) => t === 'bill' },
  { kind: 'coordinator', test: (t) => t === 'remote-control' },
  { kind: 'coordinator', test: (t) => t.includes('coordinator') },
  { kind: 'journal', test: (t) => t.includes('journal') || t.includes('second-brain') },
  { kind: 'research', test: (t) => t.includes('research') || t.startsWith('explore') },
  { kind: 'upkeep', test: (t) => t.includes('friction') },
]

export const KIND_OVERRIDES_KEY = 'lumbergh:sessionKinds'

export type KindOverrides = Record<string, SessionKind>

function basename(path: string | null | undefined): string {
  if (!path) return ''
  return path.replace(/\/+$/, '').split('/').pop() ?? ''
}

type KindInput = Pick<SessionBase, 'name' | 'workdir' | 'kind'>

/** Whether the server stores groups: its sessions carry a `kind` key (null when
 * unset). An older server leaves the key out, and groups fall back to this
 * browser's localStorage picks. */
export function backendTracksKind(session: Partial<KindInput>): boolean {
  return Object.prototype.hasOwnProperty.call(session, 'kind')
}

/** The kind a session would get from the rules alone. */
export function ruleKind(session: Pick<SessionBase, 'name' | 'workdir'>): SessionKind {
  const texts = [session.name, basename(session.workdir)].map((t) => t.toLowerCase())
  for (const rule of KIND_RULES) {
    if (texts.some((t) => t && rule.test(t))) return rule.kind
  }
  return 'code'
}

/** A group pinned on the server wins; then (only against a server that doesn't
 * store groups) this browser's own pick; then the name rules. */
export function sessionKind(session: KindInput, overrides: KindOverrides = {}): SessionKind {
  if (session.kind && SESSION_KINDS.includes(session.kind)) return session.kind
  if (backendTracksKind(session)) return ruleKind(session)
  const forced = overrides[session.name]
  if (forced && SESSION_KINDS.includes(forced)) return forced
  return ruleKind(session)
}

export interface KindMigration {
  /** Browser picks to copy to the server (it has nothing for these yet). */
  push: { name: string; kind: SessionKind }[]
  /** Browser picks the server already settles, safe to forget locally. */
  drop: string[]
}

/** Moving this browser's old localStorage picks to the server, once each: picks for
 * sessions the server has no group for are pushed; picks it already has a group for
 * are dropped (the server wins); picks for sessions not around right now wait. */
export function planKindMigration(sessions: KindInput[], overrides: KindOverrides): KindMigration {
  const byName = new Map(sessions.map((s) => [s.name, s]))
  const plan: KindMigration = { push: [], drop: [] }
  for (const [name, kind] of Object.entries(overrides)) {
    const s = byName.get(name)
    if (!s || !backendTracksKind(s)) continue
    if (s.kind) plan.drop.push(name)
    else plan.push.push({ name, kind })
  }
  return plan
}

export function readKindOverrides(): KindOverrides {
  try {
    if (typeof localStorage === 'undefined') return {}
    const raw = localStorage.getItem(KIND_OVERRIDES_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {}
    const out: KindOverrides = {}
    for (const [name, kind] of Object.entries(parsed)) {
      if (SESSION_KINDS.includes(kind as SessionKind)) out[name] = kind as SessionKind
    }
    return out
  } catch {
    return {}
  }
}

/** Set (or with `null`, clear) one session's override. Returns the new map. */
export function writeKindOverride(name: string, kind: SessionKind | null): KindOverrides {
  const next = { ...readKindOverrides() }
  if (kind) next[name] = kind
  else delete next[name]
  try {
    localStorage.setItem(KIND_OVERRIDES_KEY, JSON.stringify(next))
  } catch {
    // Private mode / storage disabled: the override just won't stick.
  }
  return next
}

/** Forget some of this browser's picks (after they reached the server). */
export function forgetKindOverrides(names: string[]): KindOverrides {
  const next = { ...readKindOverrides() }
  for (const n of names) delete next[n]
  try {
    if (Object.keys(next).length === 0) localStorage.removeItem(KIND_OVERRIDES_KEY)
    else localStorage.setItem(KIND_OVERRIDES_KEY, JSON.stringify(next))
  } catch {
    // Storage disabled: nothing to forget.
  }
  return next
}

/** The kind resolver the explorer and Alt+Arrow share by default. */
export function storedKindOf(session: KindInput): SessionKind {
  return sessionKind(session, readKindOverrides())
}
