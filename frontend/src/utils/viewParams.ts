import type { FocusTarget } from './focusMode'

/** Right-hand tabs a link can open. */
export const LINK_TABS = ['git', 'files', 'prs', 'todos', 'prompts', 'shared'] as const
export type LinkTab = (typeof LINK_TABS)[number]

export interface ViewParams {
  tab?: LinkTab
  focus?: FocusTarget
  /** Two commits whose diff the Git tab opens on. */
  compare?: { base: string; head: string }
}

const FOCUS_WORDS: Record<string, FocusTarget> = {
  split: 'none',
  none: 'none',
  terminal: 'main',
  main: 'main',
  panel: 'panel',
}

/** A bookmarkable arrangement of the session page, read from its URL:
 * `?tab=prs|git|files|todos|prompts|shared` puts that tab in front, and
 * `?focus=split|terminal|panel` picks the layout. `?compare=<base>..<head>` opens the Git tab
 * on the diff between two commits. Unknown or missing values are
 * ignored, so a plain link behaves exactly as before (`?tab=gripes` opens the gripes panel
 * instead, see useGripes). */
export function readViewParams(search: string): ViewParams {
  const q = new URLSearchParams(search)
  const out: ViewParams = {}
  const tab = q.get('tab')?.toLowerCase()
  if (tab && (LINK_TABS as readonly string[]).includes(tab)) out.tab = tab as LinkTab
  const focus = q.get('focus')?.toLowerCase()
  if (focus && focus in FOCUS_WORDS) out.focus = FOCUS_WORDS[focus]
  const range = q.get('compare')?.match(/^([0-9a-f]{7,64})\.\.([0-9a-f]{7,64})$/i)
  if (range) out.compare = { base: range[1], head: range[2] }
  return out
}
