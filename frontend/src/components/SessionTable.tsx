import { useEffect, useMemo, useState } from 'react'
import type { ComponentProps } from 'react'
import { useNavigate } from 'react-router-dom'
import { ChevronDown, ChevronRight, ChevronUp } from 'lucide-react'
import ScheduledClock from './ScheduledClock'
import UpdateMarker from './UpdateMarker'
import type { Session } from './SessionCard'
import SessionCard, { SessionCardFooter } from './SessionCard'
import SessionCardActions from './SessionCardActions'
import SessionCardEditForm from './SessionCardEditForm'
import ReviewChangesButton from './ReviewChanges'
import { useSessionActions } from '../hooks/useSessionActions'
import {
  explorerStatusText,
  getSessionStatus,
  shortAge,
  statusColorClasses,
} from '../utils/sessionStatus'
import { explorerGroups } from '../utils/sessionOrder'
import { SESSION_KIND_LABELS, storedKindOf } from '../utils/sessionKind'
import type { SessionKind } from '../utils/sessionKind'
import { runsOnLabel } from '../utils/runsOn'
import {
  lastActiveAt,
  sortSessionRows,
  type SortKey,
  type SortState,
} from '../utils/sessionTableSort'

interface Handlers {
  onDelete: (name: string, cleanupWorktree?: boolean) => void
  onUpdate: ComponentProps<typeof SessionCard>['onUpdate']
  onReset: (name: string) => void
  cloudAtLimit?: boolean
  babysatSessions: Set<string>
  onToggleBabysit: (name: string, babysat: boolean) => void
}

const shortPath = (p: string | null) => (p ? p.replace(/^\/home\/[^/]+\//, '~/') : '')

const COLUMNS: { key: SortKey | null; label: string; className: string }[] = [
  { key: 'status', label: 'Status', className: 'w-28' },
  { key: 'name', label: 'Session', className: 'w-64' },
  { key: null, label: 'Branch', className: 'w-40' },
  { key: 'worked', label: 'Worked on', className: '' },
  { key: 'active', label: 'Last active', className: 'w-28' },
  { key: null, label: '', className: 'w-56' },
]

/** The current time, refreshed every 30s so relative ages tick without polling. */
function useNow(): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 30_000)
    return () => clearInterval(id)
  }, [])
  return now
}

/** Desktop dashboard as a details view: one dense row per session, grouped by the
 * sidebar's kinds, sortable by column, with every action the cards have. Inactive
 * sessions get their own group at the end. */
export default function SessionTable({
  alive,
  dead,
  ...handlers
}: { alive: Session[]; dead: Session[] } & Handlers) {
  const [sort, setSort] = useState<SortState | null>(null)
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const now = useNow()

  const groups = useMemo(() => {
    const live = explorerGroups(alive, storedKindOf).map((g) => ({
      key: g.kind as string,
      label: SESSION_KIND_LABELS[g.kind as SessionKind],
      rows: g.rows.map((r) => ({ session: r.session as Session, nested: !!r.parent })),
    }))
    if (dead.length) {
      live.push({
        key: 'inactive',
        label: 'Inactive',
        rows: dead.map((s) => ({ session: s, nested: false })),
      })
    }
    return live.map((g) => ({ ...g, rows: sort ? sortSessionRows(g.rows, sort, now) : g.rows }))
  }, [alive, dead, sort, now])

  const clickHeader = (key: SortKey) =>
    setSort((s) =>
      !s || s.key !== key ? { key, dir: 'asc' } : s.dir === 'asc' ? { key, dir: 'desc' } : null
    )

  return (
    <table className="w-full text-sm border-separate border-spacing-0" data-testid="session-table">
      <thead>
        <tr className="text-left text-xs text-text-tertiary">
          {COLUMNS.map((c) => (
            <th
              key={c.label || 'actions'}
              className={`font-medium px-2 py-1.5 border-b border-border-default ${c.className} ${
                c.key ? 'cursor-pointer select-none hover:text-text-primary' : ''
              }`}
              onClick={c.key ? () => clickHeader(c.key as SortKey) : undefined}
            >
              <span className="inline-flex items-center gap-1">
                {c.label}
                {c.key &&
                  sort?.key === c.key &&
                  (sort.dir === 'asc' ? <ChevronUp size={12} /> : <ChevronDown size={12} />)}
              </span>
            </th>
          ))}
        </tr>
      </thead>
      {groups.map((g) => (
        <tbody key={g.key}>
          <tr>
            <td colSpan={COLUMNS.length} className="pt-3 pb-1 px-2">
              <button
                onClick={() =>
                  setCollapsed((c) => {
                    const next = new Set(c)
                    if (next.has(g.key)) next.delete(g.key)
                    else next.add(g.key)
                    return next
                  })
                }
                className="inline-flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wide text-text-tertiary hover:text-text-primary"
              >
                {collapsed.has(g.key) ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
                {g.label}
                <span className="font-normal">{g.rows.length}</span>
              </button>
            </td>
          </tr>
          {!collapsed.has(g.key) &&
            g.rows.map((r) => (
              <SessionRow
                key={r.session.name}
                session={r.session}
                nested={r.nested && !sort}
                now={now}
                {...handlers}
              />
            ))}
        </tbody>
      ))}
    </table>
  )
}

function SessionRow({
  session,
  nested,
  now,
  onDelete,
  onUpdate,
  onReset,
  cloudAtLimit,
  babysatSessions,
  onToggleBabysit,
}: { session: Session; nested: boolean; now: number } & Handlers) {
  const navigate = useNavigate()
  const actions = useSessionActions(session, { onDelete, onUpdate, onReset, cloudAtLimit })

  const open = () => {
    if (actions.isEditing) return
    if (session.paused) onUpdate(session.name, { paused: false })
    navigate(`/session/${session.name}`)
  }

  if (actions.isEditing) {
    return (
      <tr>
        <td colSpan={COLUMNS.length} className="p-2">
          <SessionCardEditForm
            sessionName={session.name}
            displayName={session.displayName}
            description={session.description}
            agentProvider={session.agentProvider ?? null}
            tabVisibility={session.tabVisibility ?? null}
            onSave={onUpdate}
            onCancel={actions.stopEditing}
          />
        </td>
      </tr>
    )
  }

  return (
    <tr
      onClick={open}
      data-testid={`session-row-${session.name}`}
      className={`group cursor-pointer hover:bg-bg-glass-hover ${session.paused ? 'opacity-50' : ''}`}
    >
      <StatusCell session={session} now={now} />
      <NameCell session={session} nested={nested} />
      <BranchCell session={session} />
      <WorkedCell session={session} now={now} />
      <td className={CELL + ' whitespace-nowrap text-xs text-text-tertiary'}>
        {ago(lastActiveAt(session), now)}
      </td>
      <td className={CELL} onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-end gap-2">
          {session.alive && session.workdir && (
            <ReviewChangesButton sessionName={session.name} compact />
          )}
          <SessionCardFooter
            session={session}
            cloudAtLimit={cloudAtLimit}
            babysat={babysatSessions.has(session.name)}
            onToggleCloud={actions.onToggleCloud}
            onToggleTheOne={actions.onToggleTheOne}
            onToggleBabysit={onToggleBabysit}
            compact
          />
          <SessionCardActions
            alive={session.alive}
            paused={session.paused}
            onTogglePaused={actions.onTogglePaused}
            onEdit={actions.onEdit}
            onReset={actions.onReset}
            onDelete={actions.onDelete}
          />
        </div>
      </td>
    </tr>
  )
}

const CELL = 'px-2 py-1.5 border-b border-border-subtle'

const ago = (iso: string | null | undefined, now: number) => {
  const age = shortAge(iso ?? null, now)
  return age ? `${age} ago` : '—'
}

function StatusCell({ session, now }: { session: Session; now: number }) {
  const status = getSessionStatus(session)
  const colors = statusColorClasses[status.color]
  return (
    <td className={CELL + ' whitespace-nowrap'}>
      <span className="inline-flex items-center gap-2">
        <span className={`w-2 h-2 rounded-full ${colors.dot}`} title={status.label} />
        <span className={`text-xs ${colors.text}`}>{explorerStatusText(session, now)}</span>
        {session.reviewState === 'running' && (
          <span className="text-xs text-action">reviewing…</span>
        )}
      </span>
    </td>
  )
}

function NameCell({ session, nested }: { session: Session; nested: boolean }) {
  const title = session.displayName || session.name
  const runsOn = runsOnLabel(session)
  const indent = nested ? 'pl-4' : ''
  return (
    <td className={CELL + ' max-w-0'}>
      <div className={`truncate font-medium text-text-primary ${indent}`} title={title}>
        {nested && <span className="text-text-muted mr-1">└</span>}
        {session.theOne && <span className="text-amber mr-1">★</span>}
        <ScheduledClock jobs={session.scheduled} className="mr-1" />
        <UpdateMarker pending={session.updatePending} className="mr-1" />
        {title}
      </div>
      <div
        className={`flex min-w-0 text-xs text-text-tertiary ${indent}`}
        title={[session.workdir, runsOn].filter(Boolean).join(' · ')}
      >
        <span className="truncate">{shortPath(session.workdir) || 'no folder'}</span>
        {/* Kept whole: a long path truncates first, never the label. */}
        {runsOn && (
          <span className="shrink-0 whitespace-nowrap text-cyan-400">&nbsp;· {runsOn}</span>
        )}
      </div>
    </td>
  )
}

/** What the session last worked on: Claude's last reply (from its Stop hook), else the
 * AI status summary, else its description; full text on hover, age underneath. */
function WorkedCell({ session, now }: { session: Session; now: number }) {
  const text = session.lastReply || session.status || session.description
  const at = session.lastReply
    ? session.lastReplyAt
    : session.status
      ? session.statusUpdatedAt
      : null
  return (
    <td className={CELL + ' max-w-0'}>
      <div className="truncate text-text-secondary" title={text ?? ''} data-testid="worked-on">
        {text || <span className="text-text-muted">—</span>}
      </div>
      {text && at && <div className="text-[11px] text-text-tertiary">{ago(at, now)}</div>}
    </td>
  )
}

/** Branch name (or detached commit) and uncommitted work: "+12 −3 · 4 files" / "clean". */
function BranchCell({ session }: { session: Session }) {
  const git = session.git
  const name =
    git?.branch ??
    (git?.detached ? `detached @${git.detached}` : null) ??
    session.worktreeBranch ??
    null
  const files = git?.files ?? null
  return (
    <td className={CELL + ' max-w-0'}>
      <div className="truncate font-mono text-xs text-text-secondary" title={name ?? ''}>
        {name ?? <span className="text-text-muted">—</span>}
      </div>
      {git && files !== null && (
        <div className="text-[11px] tabular-nums" data-testid="git-changes">
          {files > 0 ? (
            <>
              <span className="text-success">+{git.insertions}</span>{' '}
              <span className="text-danger">−{git.deletions}</span>
              <span className="text-text-tertiary">
                {' '}
                · {files} file{files === 1 ? '' : 's'}
              </span>
            </>
          ) : (
            <span className="text-text-muted">clean</span>
          )}
        </div>
      )}
    </td>
  )
}
