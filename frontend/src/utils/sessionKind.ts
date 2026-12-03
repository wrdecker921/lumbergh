import type { SessionBase } from './sessionStatus'

/** The explorer's groups, in the order they are drawn (and Alt+Arrow walks them). */
export type SessionKind = 'coordinator' | 'code' | 'research' | 'journal'

export const SESSION_KINDS: SessionKind[] = ['coordinator', 'code', 'research', 'journal']

export const SESSION_KIND_LABELS: Record<SessionKind, string> = {
  coordinator: 'Coordinator',
  code: 'Code',
  research: 'Research',
  journal: 'Journal',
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
]

export const KIND_OVERRIDES_KEY = 'lumbergh:sessionKinds'

export type KindOverrides = Record<string, SessionKind>

function basename(path: string | null | undefined): string {
  if (!path) return ''
  return path.replace(/\/+$/, '').split('/').pop() ?? ''
}

/** The kind a session would get from the rules alone. */
export function ruleKind(session: Pick<SessionBase, 'name' | 'workdir'>): SessionKind {
  const texts = [session.name, basename(session.workdir)].map((t) => t.toLowerCase())
  for (const rule of KIND_RULES) {
    if (texts.some((t) => t && rule.test(t))) return rule.kind
  }
  return 'code'
}

/** A per-browser override (by session name) beats the rules. */
export function sessionKind(
  session: Pick<SessionBase, 'name' | 'workdir'>,
  overrides: KindOverrides = {}
): SessionKind {
  const forced = overrides[session.name]
  if (forced && SESSION_KINDS.includes(forced)) return forced
  return ruleKind(session)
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

/** The kind resolver the explorer and Alt+Arrow share by default. */
export function storedKindOf(session: Pick<SessionBase, 'name' | 'workdir'>): SessionKind {
  return sessionKind(session, readKindOverrides())
}
