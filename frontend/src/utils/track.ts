import { getApiBase } from '../config'

/** What the page counts: names only, never what anything is about. To count another button,
 * add its name here and to PAGE_EVENTS in backend/lumbergh/usage.py (which drops any other),
 * and put it on the element as a fixed `data-track="..."`. */
export const TRACKED = [
  'nav.home',
  'nav.session',
  'nav.tab.git',
  'nav.tab.files',
  'nav.tab.prs',
  'nav.tab.todos',
  'nav.tab.prompts',
  'nav.tab.shared',
  'nav.tab.terminal',
  'pr.list',
  'pr.open_github',
  'pr.review',
  'pr.queue',
  'pr.queue_open',
  'pr.queue_retry',
  'pr.queue_done',
  'pr.reviewed_open',
  'review.open',
  'review.send',
  'review.dismiss',
  'gripe.megaphone',
  'gripe.panel',
  'gripe.press.launch',
  'gripe.press.keep',
  'gripe.press.unkeep',
  'gripe.press.undo',
  'gripe.press.drop',
  'gripe.press.linear',
  'gripe.press.merge',
  'gripe.press.open',
  'error.page',
] as const

export type Tracked = (typeof TRACKED)[number]

const KNOWN = new Set<string>(TRACKED)
const FLUSH_MS = 3000
/** More than this in one go is a loop, not a person. */
const MOST = 50

/** The same name again this soon is one act: a double click, or React's dev build mounting
 * everything twice. */
const SAME_MS = 400

let last = { name: '', at: 0 }
let waiting: string[] = []
let timer = 0

function send() {
  window.clearTimeout(timer)
  timer = 0
  const events = waiting
  waiting = []
  if (events.length === 0) return
  try {
    // keepalive: still sent when the page is closing. Nobody waits for the answer.
    void fetch(`${getApiBase()}/usage`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ events }),
      keepalive: true,
    }).catch(() => {})
  } catch {
    // counting is never worth an error
  }
}

/** Count one named thing. Unknown names are ignored. */
export function track(name: string) {
  if (!KNOWN.has(name) || waiting.length >= MOST) return
  const now = Date.now()
  const again = name === last.name && now - last.at < SAME_MS
  last = { name, at: now }
  if (again) return
  waiting.push(name)
  if (!timer) timer = window.setTimeout(send, FLUSH_MS)
}

/** One listener for the whole page: a click on, or inside, an element with `data-track`
 * counts that fixed name. Nothing else about the click is looked at. Returns its undo. */
export function startTracking(): () => void {
  const click = (e: MouseEvent) => {
    const el = e.target instanceof Element ? e.target.closest('[data-track]') : null
    if (el && !(el as HTMLButtonElement).disabled) track(el.getAttribute('data-track') ?? '')
  }
  const broke = () => track('error.page')
  const leaving = () => {
    if (document.visibilityState === 'hidden') send()
  }
  document.addEventListener('click', click, true)
  window.addEventListener('error', broke)
  window.addEventListener('unhandledrejection', broke)
  document.addEventListener('visibilitychange', leaving)
  return () => {
    document.removeEventListener('click', click, true)
    window.removeEventListener('error', broke)
    window.removeEventListener('unhandledrejection', broke)
    document.removeEventListener('visibilitychange', leaving)
  }
}
