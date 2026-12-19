import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronDown, ChevronRight, X } from 'lucide-react'
import { getApiBase } from '../config'
import { useGripes } from '../hooks/useGripes'
import {
  ACTION_LABEL,
  YOUR_MOVE,
  actionsFor,
  groupGripes,
  since,
  waited,
  type GripeAction,
  type GripeGroup,
  type GripeRecord,
} from '../utils/gripeView'

/** How often the view asks whether anything changed, while it is on screen. */
const POLL_MS = 5000
const ASK_MS = 120_000
/** Rows that say why they are where they are: held, in line, stopped, or (at work) why a
 * Drop has not gone through. */
const SHOWS_WHY = new Set(['new', 'feature', 'queued', 'working', 'waiting', 'needs_a_look'])

interface Asked {
  action: GripeAction
  status: string | null
  inDev: boolean
  at: number
}
const enc = encodeURIComponent

async function call(url: string, body?: object): Promise<Record<string, unknown>> {
  try {
    const res = await fetch(url, {
      method: body === undefined ? 'GET' : 'POST',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      const d = (data as { detail?: unknown }).detail
      return { problem: typeof d === 'string' ? d : `${res.status}` }
    }
    return data as Record<string, unknown>
  } catch {
    return { problem: 'could not reach Lumbergh (is the server running?)' }
  }
}

interface Detail {
  ticket: string | null
  note: string | null
  page: string | null
  images: string[]
}

/** The expanded part of a row: the worker's two lines, the reason, the ticket, and
 * Billy's own gripe. Everything here is untrusted text and is shown as text. */
function GripeDetail({ g }: { g: GripeRecord }) {
  const [detail, setDetail] = useState<Detail | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    let gone = false
    void call(`${getApiBase()}/gripe/${enc(g.id)}/detail`).then((d) => {
      if (gone) return
      if (typeof d.problem === 'string') setProblem(d.problem)
      else setDetail(d as unknown as Detail)
    })
    return () => {
      gone = true
    }
  }, [g.id])
  const line = (label: string, text: string | null) =>
    text ? (
      <p className="mt-1">
        <span className="text-text-tertiary">{label}: </span>
        <span className="text-text-secondary">{text}</span>
      </p>
    ) : null
  return (
    <div className="mt-2 pl-5 text-xs" data-testid={`gripe-detail-${g.id}`}>
      {g.in_dev && line('What changed', g.summary)}
      {g.in_dev && line('To check', g.how_to_check)}
      {SHOWS_WHY.has(g.status ?? '') && line('Why', g.why)}
      {problem && <p className="mt-1 text-danger">{problem}</p>}
      {!detail && !problem && <p className="mt-1 text-text-tertiary">Loading…</p>}
      {detail?.note && (
        <div className="mt-2">
          <div className="text-text-tertiary">
            Your gripe{detail.page ? ` (from ${detail.page})` : ''}:
          </div>
          <p className="mt-0.5 whitespace-pre-wrap text-text-secondary">{detail.note}</p>
        </div>
      )}
      {detail && detail.images.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-2">
          {detail.images.map((name) => {
            const src = `${getApiBase()}/gripe/${enc(g.id)}/image/${enc(name)}`
            return (
              <a key={name} href={src} target="_blank" rel="noreferrer" title="Open full size">
                <img
                  src={src}
                  alt={`picture ${name}`}
                  loading="lazy"
                  className="h-20 max-w-[10rem] object-cover rounded border border-border-default"
                />
              </a>
            )
          })}
        </div>
      )}
      {detail?.ticket && (
        <details className="mt-2">
          <summary className="cursor-pointer text-text-tertiary">Ticket</summary>
          <pre className="mt-1 whitespace-pre-wrap font-sans text-text-secondary">
            {detail.ticket}
          </pre>
        </details>
      )}
    </div>
  )
}

function GripeItem({
  g,
  now,
  yourMove,
  asked,
  onAct,
}: {
  g: GripeRecord
  now: number
  yourMove: boolean
  /** The action asked for on this row and not yet reflected in the list. */
  asked: GripeAction | null
  onAct: (g: GripeRecord, a: GripeAction) => void
}) {
  const [open, setOpen] = useState(false)
  const actions = actionsFor(g).filter((a) => a !== 'open' || g.session)
  const label = (a: GripeAction) =>
    a === 'unkeep' && g.status === 'dropped' ? 'Bring back' : ACTION_LABEL[a]
  const kept = g.status === 'kept'
  return (
    <li
      className={`px-3 py-2 border-b border-border-subtle hover:bg-control-bg ${
        yourMove ? 'border-l-2 border-l-action' : ''
      }`}
      data-testid={`gripe-row-${g.id}`}
    >
      <div className="flex items-baseline gap-2 min-w-0">
        <button
          onClick={() => setOpen((o) => !o)}
          className="shrink-0 self-center text-text-tertiary hover:text-text-primary"
          aria-label={open ? 'Hide details' : 'Show details'}
          aria-expanded={open}
          data-testid={`gripe-expand-${g.id}`}
        >
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </button>
        {g.size && (
          <span className="shrink-0 font-mono text-text-tertiary" title="Size">
            {g.size}
          </span>
        )}
        <span className="flex-1 min-w-0 truncate text-text-primary" title={g.title ?? ''}>
          {g.title || '(no title)'}
        </span>
      </div>
      <div className="mt-1 flex items-center gap-2 pl-5 text-xs text-text-tertiary">
        <span data-testid={`gripe-age-${g.id}`}>
          {kept ? `in dev ${waited(since(g), now)}` : waited(since(g), now)}
        </span>
        {SHOWS_WHY.has(g.status ?? '') && g.why && (
          <span className="min-w-0 truncate text-text-secondary" title={g.why}>
            {g.why}
          </span>
        )}
        {g.status === 'ready_to_try' && g.how_to_check && (
          <span className="min-w-0 truncate text-text-secondary" title={g.how_to_check}>
            {g.how_to_check}
          </span>
        )}
        <span className="ml-auto flex shrink-0 items-center gap-1.5">
          {asked && <span data-testid={`gripe-asked-${g.id}`}>asked…</span>}
          {actions.map((a, i) =>
            a === 'open' ? (
              <Link
                key={a}
                to={`/session/${enc(g.session ?? '')}`}
                className="px-2 py-0.5 rounded border border-border-default text-text-secondary hover:bg-control-bg-hover"
                data-testid={`gripe-open-${g.id}`}
              >
                {label(a)}
              </Link>
            ) : (
              <button
                key={a}
                onClick={() => onAct(g, a)}
                disabled={asked !== null}
                data-testid={`gripe-${a}-${g.id}`}
                className={
                  i === 0
                    ? 'px-2.5 py-0.5 rounded border border-action bg-action/25 text-text-primary font-medium hover:bg-action/40 disabled:opacity-50'
                    : 'px-2 py-0.5 rounded border border-border-default text-text-secondary hover:bg-control-bg-hover disabled:opacity-50'
                }
              >
                {asked === a && a === 'launch' ? 'Starting…' : label(a)}
              </button>
            )
          )}
        </span>
      </div>
      {open && <GripeDetail g={g} />}
    </li>
  )
}

function GripeList({
  groups,
  now,
  asked,
  onAct,
}: {
  groups: GripeGroup[]
  now: number
  asked: Record<string, GripeAction>
  onAct: (g: GripeRecord, a: GripeAction) => void
}) {
  if (groups.length === 0)
    return (
      <p className="px-3 py-3 text-text-tertiary" data-testid="gripes-empty">
        No gripes. Send one with the gripe button in the header.
      </p>
    )
  return (
    <>
      {groups.map((grp) => (
        <section
          key={grp.key}
          data-testid={`gripes-${grp.key}`}
          className={grp.key === 'needs' ? 'bg-control-bg/40 border-b border-border-default' : ''}
        >
          <h3 className="px-3 pt-5 pb-1.5 text-sm font-semibold text-text-primary">
            {grp.title} <span className="font-normal text-text-secondary">· {grp.rows.length}</span>
          </h3>
          <ul>
            {grp.rows.map((g) => (
              <GripeItem
                key={g.id}
                g={g}
                now={now}
                yourMove={YOUR_MOVE.has(grp.key)}
                asked={asked[g.id] ?? null}
                onAct={onAct}
              />
            ))}
          </ul>
        </section>
      ))}
    </>
  )
}

/** Every gripe, grouped by where it stands in the gripe flow (Needs you first), with the
 * next step on each row. Kept in step with the flow by a cheap change check, only while
 * the page is on screen. */
function GripesView({ onClose }: { onClose: () => void }) {
  const { setCount } = useGripes()
  const [rows, setRows] = useState<GripeRecord[] | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  // Asked-for actions the list does not show yet: the row's status when asked, and when.
  const [asked, setAsked] = useState<Record<string, Asked>>({})
  const version = useRef<string | null>(null)
  const [now, setNow] = useState(0) // when the list was read, for the ages shown

  const apply = useCallback(
    (d: Record<string, unknown>) => {
      if (typeof d.problem === 'string') {
        setProblem(d.problem)
        return
      }
      setProblem(null)
      version.current = typeof d.version === 'string' ? d.version : null
      const list = Array.isArray(d.gripes) ? (d.gripes as GripeRecord[]) : []
      setRows(list)
      const nowSeconds = Date.now() / 1000
      setNow(nowSeconds)
      const waiting = groupGripes(list, nowSeconds).filter((x) => YOUR_MOVE.has(x.key))
      setCount(waiting.reduce((n, x) => n + x.rows.length, 0))
      // An ask is done once its row moved on, or is no longer in dev (or after a couple of
      // minutes, to be safe).
      const where = new Map(list.map((g) => [g.id, `${g.status}/${g.in_dev}`]))
      setAsked((s) =>
        Object.fromEntries(
          Object.entries(s).filter(
            ([id, a]) => where.get(id) === `${a.status}/${a.inDev}` && Date.now() - a.at < ASK_MS
          )
        )
      )
    },
    [setCount]
  )

  const load = useCallback(() => call(`${getApiBase()}/gripe/list`).then(apply), [apply])

  useEffect(() => {
    let gone = false
    void call(`${getApiBase()}/gripe/list`).then((d) => !gone && apply(d))
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return
      void call(`${getApiBase()}/gripe/version`).then((d) => {
        if (typeof d.version === 'string' && d.version !== version.current) void load()
      })
    }, POLL_MS)
    return () => {
      gone = true
      window.clearInterval(timer)
    }
  }, [apply, load])

  const act = async (g: GripeRecord, a: GripeAction) => {
    const atWork = g.status === 'working' || g.status === 'waiting'
    if (a === 'drop' && atWork && !window.confirm('Stop this worker and drop the gripe?')) return
    setAsked((s) => ({
      ...s,
      [g.id]: { action: a, status: g.status, inDev: g.in_dev, at: Date.now() },
    }))
    setProblem(null)
    const d = await call(`${getApiBase()}/gripe/${enc(g.id)}/${a}`, {})
    if (typeof d.problem === 'string') {
      setProblem(`${ACTION_LABEL[a]}: ${d.problem}`)
      setAsked((s) => {
        const next = { ...s }
        delete next[g.id]
        return next
      })
    } else {
      void load() // a launch has already moved it; the rest move within seconds
    }
  }

  return (
    <div className="h-full flex flex-col text-sm">
      <div className="flex items-center gap-2 px-3 py-2 border-b border-border-default">
        <span className="font-medium text-text-primary">Gripes</span>
        <span className="text-xs text-text-tertiary">changes land on dev; only kept ones ship</span>
        <button
          onClick={onClose}
          className="ml-auto p-1 rounded text-text-tertiary hover:text-text-primary hover:bg-control-bg-hover"
          title="Close (Esc)"
          aria-label="Close gripes"
          data-testid="gripes-close"
        >
          <X size={16} />
        </button>
      </div>
      {problem && <p className="px-3 py-2 text-xs text-danger">{problem}</p>}
      <div className="flex-1 min-h-0 overflow-y-auto">
        {rows === null ? (
          !problem && <p className="px-3 py-3 text-text-tertiary">Loading gripes…</p>
        ) : (
          <GripeList
            groups={groupGripes(rows, now)}
            now={now}
            asked={Object.fromEntries(Object.entries(asked).map(([id, x]) => [id, x.action]))}
            onAct={(g, a) => void act(g, a)}
          />
        )}
      </div>
    </div>
  )
}

/** Esc typed into the page (a terminal, a text box) or meant for a dialog on top of it is not
 * for the panel. */
function escIsForPanel(e: KeyboardEvent, panel: HTMLElement | null): boolean {
  if (e.key !== 'Escape' || e.defaultPrevented) return false
  if (document.querySelector('.fixed.inset-0')) return false
  const at = e.target instanceof HTMLElement ? e.target : null
  return (
    !at || Boolean(panel?.contains(at)) || !at.closest('input, textarea, select, [contenteditable]')
  )
}

/** The gripes, over the right side of whatever page he is on. Nothing is dimmed or blocked:
 * the page beside it stays usable, so he can read what to check while checking it. */
export default function GripesPanel() {
  const { open, setOpen } = useGripes()
  const panel = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!open) return
    const before = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const box = panel.current
    box?.focus({ preventScroll: true })
    const onKey = (e: KeyboardEvent) => {
      if (escIsForPanel(e, box)) setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      // Back to where he was typing, unless he has gone somewhere else meanwhile.
      const at = document.activeElement
      if (before?.isConnected && (!at || at === document.body || box?.contains(at)))
        before.focus({ preventScroll: true })
    }
  }, [open, setOpen])
  if (!open) return null
  return (
    <aside
      ref={panel}
      tabIndex={-1}
      aria-label="Gripes"
      data-testid="gripes-panel"
      className="gripes-panel absolute inset-y-0 right-0 z-40 w-full sm:w-[26rem] bg-bg-surface border-l border-border-default shadow-[var(--shadow-high)] outline-none"
    >
      <GripesView onClose={() => setOpen(false)} />
    </aside>
  )
}
