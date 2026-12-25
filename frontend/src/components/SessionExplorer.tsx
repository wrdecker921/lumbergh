import { useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { ChevronsLeft, ChevronsRight, MoreHorizontal, Trash2, UserRoundCog } from 'lucide-react'
import { getApiBase } from '../config'
import type { SessionBase } from '../utils/sessionStatus'
import ScheduledClock from './ScheduledClock'
import UpdateMarker from './UpdateMarker'
import {
  explorerStatusText,
  getSessionStatus,
  parseSessionsPayload,
  sessionIsAsking,
  shortAge,
  statusColorClasses,
} from '../utils/sessionStatus'
import type { ExplorerGroup, ExplorerRow } from '../utils/sessionOrder'
import { explorerGroups } from '../utils/sessionOrder'
import type { KindOverrides, SessionKind } from '../utils/sessionKind'
import {
  SESSION_KINDS,
  SESSION_KIND_LABELS,
  backendTracksKind,
  forgetKindOverrides,
  planKindMigration,
  readKindOverrides,
  sessionKind,
  writeKindOverride,
} from '../utils/sessionKind'
import { initialsFor } from '../utils/sessionInitials'
import RestartAllIdleButton from './RestartAllIdleButton'
import ReapPanel from './ReapPanel'
import type { CommEntry, CommMark } from '../utils/sessionComms'
import { commMarks } from '../utils/sessionComms'
import type { ExplorerMode } from '../hooks/usePanelPrefs'
import { clampExplorerWidth, readExplorerWidth, writeExplorerWidth } from '../utils/explorerWidth'
import { setShownSessionOrder, slotLabel } from '../utils/sessionNumbers'
import { useAltHeld } from '../hooks/useAltHeld'

const POLL_MS = 5000

/** Colour of the row's status word, keyed by its first word. */
const STATUS_TONES: Record<string, string> = {
  error: 'text-danger',
  needs: 'text-purple',
  working: 'text-success',
  done: 'text-warning',
}
const BILL_NAME = 'bill'

interface Props {
  currentSessionName: string
  mode: Exclude<ExplorerMode, 'hidden'>
  onModeChange: (mode: ExplorerMode) => void
}

const labelOf = (s: SessionBase) => s.displayName || s.name

/** The session page's left sidebar: every live session, grouped by kind, with
 * worktrees nested under the session on their main repo. Collapsed, it is a thin
 * rail of the same two-letter dots the header used to carry. */
export default function SessionExplorer({ currentSessionName, mode, onModeChange }: Props) {
  const navigate = useNavigate()
  const location = useLocation()
  const routeSuffix = location.pathname.endsWith('/term') ? '/term' : ''
  const [sessions, setSessions] = useState<SessionBase[]>([])
  const [loaded, setLoaded] = useState(false)
  const [comms, setComms] = useState<CommEntry[]>([])
  const [now, setNow] = useState(() => Date.now())
  const [overrides, setOverrides] = useState<KindOverrides>(() => readKindOverrides())
  const [needsOnly, setNeedsOnly] = useState(false)
  const [menu, setMenu] = useState<{ name: string; x: number; y: number } | null>(null)
  const [width, setWidth] = useState(() => readExplorerWidth())
  const [showReap, setShowReap] = useState(false)
  const asideRef = useRef<HTMLElement>(null)

  // Drag the right edge to resize. The terminal beside it refits itself through its
  // own ResizeObserver, and nothing here changes its place in the tree.
  const startResize = (e: React.MouseEvent) => {
    e.preventDefault()
    const left = asideRef.current?.getBoundingClientRect().left ?? 0
    let latest = width
    const onMove = (ev: MouseEvent) => {
      latest = clampExplorerWidth(ev.clientX - left)
      setWidth(latest)
    }
    const onUp = () => {
      document.removeEventListener('mousemove', onMove)
      document.removeEventListener('mouseup', onUp)
      document.body.style.userSelect = ''
      document.body.style.cursor = ''
      writeExplorerWidth(latest)
    }
    document.body.style.userSelect = 'none'
    document.body.style.cursor = 'col-resize'
    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseup', onUp)
  }

  useEffect(() => {
    let cancelled = false
    const load = async () => {
      try {
        const res = await fetch(`${getApiBase()}/sessions`)
        if (!res.ok || cancelled) return
        const parsed = migrateKinds(parseSessionsPayload(await res.json()), setOverrides)
        if (cancelled) return
        setSessions(parsed)
        setLoaded(true)
        setNow(Date.now())
        setComms(await fetchComms())
      } catch {
        // Ignore fetch errors; the next poll retries.
      }
    }
    load()
    const id = setInterval(load, POLL_MS)
    return () => {
      cancelled = true
      clearInterval(id)
    }
  }, [])

  useEffect(() => {
    if (!menu) return
    const close = () => setMenu(null)
    window.addEventListener('mousedown', close)
    window.addEventListener('blur', close)
    return () => {
      window.removeEventListener('mousedown', close)
      window.removeEventListener('blur', close)
    }
  }, [menu])

  const groups = useMemo(
    () => explorerGroups(sessions, (s) => sessionKind(s, overrides)),
    [sessions, overrides]
  )
  const marks = useMemo(() => commMarks(comms, sessions, now), [comms, sessions, now])
  const needsTotal = useMemo(
    () => groups.reduce((n, g) => n + g.rows.filter((r) => sessionIsAsking(r.session)).length, 0),
    [groups]
  )

  const go = (name: string) => navigate(`/session/${name}${routeSuffix}`)

  // Groups live on the server when it stores them (every browser agrees); against an
  // older server they stay in this browser's localStorage as before.
  const setKind = (name: string, kind: SessionKind | null) => {
    setMenu(null)
    const s = sessions.find((x) => x.name === name)
    if (s && backendTracksKind(s)) {
      setSessions((prev) => prev.map((x) => (x.name === name ? { ...x, kind } : x)))
      saveKindOnServer(name, kind).catch(() => {})
      return
    }
    setOverrides(writeKindOverride(name, kind))
  }

  const visibleGroups: ExplorerGroup[] =
    needsOnly && mode !== 'collapsed'
      ? groups
          .map((g) => ({ ...g, rows: g.rows.filter((r) => sessionIsAsking(r.session)) }))
          .filter((g) => g.rows.length > 0)
      : groups

  // Alt+1 .. Alt+0 count the rows on screen, in this order (sessionNumbers.ts).
  const shownNames = visibleGroups.flatMap((g) => g.rows.map((r) => r.session.name))
  const shownKey = shownNames.join('\n')
  // Nothing published before the first load, so the keys fall back to the server's order.
  useEffect(() => {
    if (loaded) setShownSessionOrder(shownKey ? shownKey.split('\n') : [])
  }, [shownKey, loaded])
  useEffect(() => () => setShownSessionOrder(null), [])
  const altHeld = useAltHeld()
  const numberOf = (name: string) => (altHeld ? slotLabel(shownNames.indexOf(name)) : null)

  if (mode === 'collapsed') {
    return (
      <aside
        data-testid="session-explorer-rail"
        className="w-[46px] shrink-0 h-full flex flex-col items-center gap-1.5 py-2 bg-bg-surface border-r border-border-default overflow-y-auto scrollbar-hide"
      >
        <button
          onClick={() => onModeChange('open')}
          title="Expand sessions"
          className="p-1 rounded text-text-tertiary hover:text-text-primary hover:bg-control-bg-hover transition-colors"
        >
          <ChevronsRight size={14} />
        </button>
        {groups.map((g, gi) => (
          <div key={g.kind} className="flex flex-col items-center gap-1.5">
            {gi > 0 && <div className="w-5 h-px bg-border-hover my-0.5" />}
            {g.rows.map((r) => (
              <RailDot
                key={r.session.name}
                row={r}
                number={numberOf(r.session.name)}
                isCurrent={r.session.name === currentSessionName}
                onClick={() => go(r.session.name)}
              />
            ))}
          </div>
        ))}
      </aside>
    )
  }

  return (
    <aside
      ref={asideRef}
      data-testid="session-explorer"
      style={{ width }}
      className="relative shrink-0 h-full flex flex-col bg-bg-surface border-r border-border-default text-sm"
    >
      <div
        data-testid="explorer-resize"
        onMouseDown={startResize}
        title="Drag to resize"
        className="absolute top-0 -right-1.5 w-3 h-full z-20 cursor-col-resize group flex justify-center"
      >
        <div className="w-[2px] h-full group-hover:bg-action transition-colors" />
      </div>
      <div className="flex items-center gap-1.5 px-2 py-2 border-b border-border-default">
        <span className="font-semibold text-text-secondary text-xs uppercase tracking-wide">
          Sessions
        </span>
        <button
          onClick={() => setNeedsOnly((v) => !v)}
          title={needsOnly ? 'Show all sessions' : 'Show only sessions that need you'}
          className={`ml-auto px-1.5 py-0.5 rounded text-[11px] tabular-nums transition-colors ${
            needsOnly
              ? 'bg-purple/20 text-purple'
              : needsTotal > 0
                ? 'bg-control-bg text-purple hover:bg-control-bg-hover'
                : 'bg-control-bg text-text-tertiary hover:bg-control-bg-hover'
          }`}
        >
          Needs you {needsTotal}
        </button>
        <RestartAllIdleButton />
        <button
          onClick={() => setShowReap(true)}
          data-testid="open-reap"
          title="Scan worktrees and remove the finished ones"
          className="p-1 rounded text-text-tertiary hover:text-text-primary hover:bg-control-bg-hover transition-colors"
        >
          <Trash2 size={14} />
        </button>
        {showReap && <ReapPanel onClose={() => setShowReap(false)} />}
        <button
          onClick={() => onModeChange('collapsed')}
          title="Collapse to rail"
          className="p-1 rounded text-text-tertiary hover:text-text-primary hover:bg-control-bg-hover transition-colors"
        >
          <ChevronsLeft size={14} />
        </button>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto py-1">
        {visibleGroups.length === 0 && (
          <p className="px-3 py-2 text-xs text-text-tertiary">
            {needsOnly ? 'Nothing needs you.' : 'No live sessions.'}
          </p>
        )}
        {visibleGroups.map((g) => {
          const needs = g.rows.filter((r) => sessionIsAsking(r.session)).length
          return (
            <section key={g.kind} className="mb-1">
              <h3 className="flex items-baseline gap-1.5 px-3 pt-2 pb-1 text-[11px] font-semibold uppercase tracking-wide text-text-tertiary">
                {SESSION_KIND_LABELS[g.kind]}
                <span className="font-normal tabular-nums">{g.rows.length}</span>
                {needs > 0 && (
                  <span className="ml-auto font-normal normal-case tracking-normal text-purple">
                    {needs} need you
                  </span>
                )}
              </h3>
              {g.rows.map((r) => (
                <ExplorerRowItem
                  key={r.session.name}
                  row={r}
                  number={numberOf(r.session.name)}
                  kind={g.kind}
                  now={now}
                  marks={marks.get(r.session.name)}
                  isCurrent={r.session.name === currentSessionName}
                  onClick={() => go(r.session.name)}
                  onMenu={(x, y) => setMenu({ name: r.session.name, x, y })}
                />
              ))}
            </section>
          )
        })}
      </div>

      {menu && (
        <KindMenu
          x={menu.x}
          y={menu.y}
          current={pinnedKind(sessions, overrides, menu.name)}
          onPick={(kind) => setKind(menu.name, kind)}
        />
      )}
    </aside>
  )
}

/** One-time move of this browser's old localStorage picks to the server (see
 * planKindMigration). Returns the sessions with the pushed picks applied, so the
 * sidebar doesn't flicker back to the rules while the PATCHes land. */
let migrating = false
function migrateKinds(
  sessions: SessionBase[],
  onOverrides: (next: KindOverrides) => void
): SessionBase[] {
  if (migrating) return sessions
  const plan = planKindMigration(sessions, readKindOverrides())
  if (plan.push.length === 0 && plan.drop.length === 0) return sessions
  migrating = true
  Promise.allSettled(plan.push.map((p) => saveKindOnServer(p.name, p.kind))).then((results) => {
    const done = plan.push.filter((_, i) => results[i].status === 'fulfilled').map((p) => p.name)
    onOverrides(forgetKindOverrides([...done, ...plan.drop]))
    migrating = false
  })
  const pushed = new Map(plan.push.map((p) => [p.name, p.kind]))
  return sessions.map((x) => (pushed.has(x.name) ? { ...x, kind: pushed.get(x.name) } : x))
}

async function saveKindOnServer(name: string, kind: SessionKind | null): Promise<void> {
  const res = await fetch(`${getApiBase()}/sessions/${encodeURIComponent(name)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind: kind ?? '' }),
  })
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
}

/** The group a session is pinned to (server, or this browser on an older server). */
function pinnedKind(
  sessions: SessionBase[],
  overrides: KindOverrides,
  name: string
): SessionKind | null {
  const s = sessions.find((x) => x.name === name)
  if (s && backendTracksKind(s)) return s.kind ?? null
  return overrides[name] ?? null
}

/** Recent sender -> receiver prompts the backend recorded; empty on any failure. */
async function fetchComms(): Promise<CommEntry[]> {
  try {
    const res = await fetch(`${getApiBase()}/comms`)
    if (!res.ok) return []
    const data = await res.json()
    return Array.isArray(data?.comms) ? data.comms : []
  } catch {
    return []
  }
}

/** Arrow colours, one per live conversation (CommMark.pair), cycling past the end. */
const ARROW_COLORS = ['text-action', 'text-amber', 'text-success', 'text-purple', 'text-danger']

/** → on the session that sent a prompt (outgoing), ← on the one that received it,
 * each coloured by conversation so a → can be matched to its ←. */
function CommArrows({ marks, now }: { marks: CommMark[]; now: number }) {
  const describe = (m: CommMark) => {
    const age = shortAge(new Date(m.at * 1000).toISOString(), now) ?? ''
    return m.dir === 'out'
      ? `sent a prompt to ${m.peer} ${age} ago`
      : `prompted by ${m.peer ?? 'someone outside tmux'} ${age} ago`
  }
  return (
    <span data-testid="comm-arrows" className="shrink-0 text-xs font-bold">
      {marks.map((m) => (
        <span
          key={`${m.dir}:${m.peer}`}
          className={ARROW_COLORS[m.pair % ARROW_COLORS.length]}
          title={describe(m)}
        >
          {m.dir === 'out' ? '→' : '←'}
        </span>
      ))}
    </span>
  )
}

function ExplorerRowItem({
  row,
  number,
  kind,
  now,
  marks,
  isCurrent,
  onClick,
  onMenu,
}: {
  row: ExplorerRow
  number: string | null
  kind: SessionKind
  now: number
  marks?: CommMark[]
  isCurrent: boolean
  onClick: () => void
  onMenu: (x: number, y: number) => void
}) {
  const s = row.session
  const isBill = s.name === BILL_NAME
  const isCoordinator = kind === 'coordinator'
  const status = getSessionStatus(s)
  const colors = statusColorClasses[status.color]
  const text = explorerStatusText(s, now)
  const statusTone = STATUS_TONES[text.split(' ')[0]] ?? 'text-text-tertiary'
  const label = labelOf(s)

  return (
    <div
      onContextMenu={(e) => {
        e.preventDefault()
        onMenu(e.clientX, e.clientY)
      }}
      className={`group relative flex items-center gap-2 pr-1 py-1 cursor-pointer transition-colors ${
        row.parent ? 'pl-5' : 'pl-3'
      } ${
        isCurrent
          ? 'bg-control-bg-hover text-text-primary'
          : 'text-text-secondary hover:bg-bg-glass-hover hover:text-text-primary'
      } ${isCoordinator ? 'border-l-2 border-action/70' : 'border-l-2 border-transparent'}`}
      onClick={onClick}
      title={`${label} — ${status.label}`}
      data-testid={`explorer-row-${s.name}`}
      data-current={isCurrent || undefined}
    >
      {number && <SlotNumber label={number} />}
      {row.parent && <span className="text-text-muted text-xs -ml-1 select-none">└</span>}
      {isBill ? (
        <span className="w-4 h-4 shrink-0 rounded-full bg-action/20 text-action flex items-center justify-center">
          <UserRoundCog size={11} />
        </span>
      ) : (
        <span
          className={`shrink-0 rounded-full ${colors.dot} ${row.parent ? 'w-1.5 h-1.5' : 'w-2 h-2'}`}
        />
      )}
      <span
        className={`flex-1 min-w-0 truncate ${isCoordinator ? 'font-semibold text-text-primary' : ''} ${
          row.parent ? 'text-[13px]' : ''
        }`}
      >
        {label}
      </span>
      <UpdateMarker pending={s.updatePending} />
      <ScheduledClock jobs={s.scheduled} size={11} />
      {marks && marks.length > 0 && <CommArrows marks={marks} now={now} />}
      <span className={`shrink-0 text-[11px] tabular-nums group-hover:hidden ${statusTone}`}>
        {text}
      </span>
      <button
        onClick={(e) => {
          e.stopPropagation()
          const rect = e.currentTarget.getBoundingClientRect()
          onMenu(rect.left, rect.bottom)
        }}
        onMouseDown={(e) => e.stopPropagation()}
        title="Change group"
        className="hidden group-hover:flex shrink-0 p-0.5 rounded text-text-tertiary hover:text-text-primary hover:bg-control-bg-hover"
      >
        <MoreHorizontal size={14} />
      </button>
    </div>
  )
}

function KindMenu({
  x,
  y,
  current,
  onPick,
}: {
  x: number
  y: number
  current: SessionKind | null
  onPick: (kind: SessionKind | null) => void
}) {
  const item = (active: boolean) =>
    `w-full text-left px-3 py-1 text-xs transition-colors hover:bg-control-bg-hover ${
      active ? 'text-text-primary font-semibold' : 'text-text-secondary'
    }`
  return (
    <div
      style={{ left: x, top: y }}
      onMouseDown={(e) => e.stopPropagation()}
      className="fixed z-50 min-w-[140px] py-1 bg-bg-elevated border border-border-default rounded-[var(--radius-md)] shadow-lg"
    >
      <p className="px-3 py-1 text-[10px] uppercase tracking-wide text-text-tertiary">Group as</p>
      {SESSION_KINDS.map((k) => (
        <button key={k} className={item(current === k)} onClick={() => onPick(k)}>
          {SESSION_KIND_LABELS[k]}
        </button>
      ))}
      <button className={item(current === null)} onClick={() => onPick(null)}>
        Auto (rules)
      </button>
    </div>
  )
}

/** The Alt+digit number beside a row, shown only while Alt is held (useAltHeld). */
function SlotNumber({ label }: { label: string }) {
  return (
    <span
      data-testid="slot-number"
      className="absolute left-0.5 top-1/2 -translate-y-1/2 z-10 min-w-[14px] px-0.5 rounded bg-action text-[10px] font-bold leading-[14px] text-center text-white tabular-nums select-none pointer-events-none"
    >
      {label}
    </span>
  )
}

function RailDot({
  row,
  number,
  isCurrent,
  onClick,
}: {
  row: ExplorerRow
  number: string | null
  isCurrent: boolean
  onClick: () => void
}) {
  const s = row.session
  const label = labelOf(s)
  const status = getSessionStatus(s)
  if (s.name === BILL_NAME) {
    return (
      <button
        onClick={onClick}
        title={`${label} — your manager`}
        className={`relative shrink-0 w-7 h-7 rounded-full bg-action/20 text-action flex items-center justify-center transition-all ${
          isCurrent
            ? 'ring-2 ring-action ring-offset-1 ring-offset-[var(--bg-surface)]'
            : 'ring-1 ring-action/40 hover:scale-110'
        }`}
      >
        <UserRoundCog size={14} />
        {number && <SlotNumber label={number} />}
      </button>
    )
  }
  const size = row.parent ? 'w-5 h-5 text-[9px]' : 'w-7 h-7 text-xs'
  return (
    <button
      onClick={onClick}
      title={`${label} — ${status.label}${row.parent ? ` · under ${row.parent}` : ''}`}
      className={`relative shrink-0 rounded-full font-bold text-black/60 flex items-center justify-center transition-all ${
        statusColorClasses[status.color].dot
      } ${size} ${
        isCurrent
          ? 'ring-2 ring-text-primary/70 ring-offset-1 ring-offset-[var(--bg-surface)]'
          : 'hover:scale-110'
      }`}
    >
      {initialsFor(label)}
      {number && <SlotNumber label={number} />}
    </button>
  )
}
