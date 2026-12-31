import { useNavigate } from 'react-router-dom'
import { useSessionActions } from '../hooks/useSessionActions'
import {
  Minus,
  Pause,
  Play,
  AlertCircle,
  Circle,
  Cloud,
  Star,
  Hand,
  MessageCircleQuestion,
} from 'lucide-react'
import BabysitToggle from './BabysitToggle'
import ScheduledClock from './ScheduledClock'
import UpdateMarker from './UpdateMarker'
import SessionCardEditForm from './SessionCardEditForm'
import SessionCardActions from './SessionCardActions'
import SessionCardBadges from './SessionCardBadges'
import GlassPanel from './ui/GlassPanel'
import type { SessionBase } from '../utils/sessionStatus'
import { getSessionStatus as getBaseStatus, statusColorClasses } from '../utils/sessionStatus'

export interface Session extends SessionBase {
  workdir: string | null
  description: string | null
  attached: boolean
  windows: number
  status?: string | null
  statusUpdatedAt?: string | null
  /** Claude's last reply, shortened (sessions reporting Claude Code hooks only). */
  lastReply?: string | null
  lastReplyAt?: string | null
  /** Last prompt sent or turn finished, from Claude Code hooks (hooked sessions only). */
  lastActivityAt?: string | null
  /** A "Review changes" run for this session: running / ready / error / sent / dismissed. */
  reviewState?: string | null
  idleStateUpdatedAt?: string | null
  type?: 'direct' | 'worktree' | 'scratch' | 'pr_review'
  worktreeParentRepo?: string | null
  worktreeBranch?: string | null
  agentProvider?: string | null
  /** The provider it runs on, and the model where known (QUA-342). */
  agent?: string | null
  model?: string | null
  tabVisibility?: Record<string, boolean> | null
  cloudEnabled?: boolean
  theOne?: boolean
  scratch?: boolean
  lastUsedAt?: string | null
  /** The folder's branch and uncommitted changes, refreshed ~1/min by the server. */
  git?: {
    branch: string | null
    detached: string | null
    files: number | null
    insertions: number
    deletions: number
  } | null
}

const statusIcons = {
  gray: Minus,
  yellow: Pause,
  green: Circle,
  red: AlertCircle,
} as const

function getSessionStatus(session: Session) {
  const base = getBaseStatus(session)
  let Icon = statusIcons[base.color as keyof typeof statusIcons] || Circle
  // Refine icons for specific states
  if (session.idleState === 'working') Icon = Play
  if (session.idleState === 'blocked') Icon = Hand
  if (session.needsAnswer && session.idleState === 'idle') Icon = MessageCircleQuestion
  return { ...base, Icon }
}

interface SessionUpdate {
  displayName?: string
  description?: string
  paused?: boolean
  agentProvider?: string
  cloudEnabled?: boolean
  theOne?: boolean
}

export function SessionCardFooter({
  session,
  cloudAtLimit,
  babysat,
  onToggleCloud,
  onToggleTheOne,
  onToggleBabysit,
  compact = false,
}: {
  session: Session
  cloudAtLimit?: boolean
  babysat?: boolean
  onToggleCloud: (e: React.MouseEvent) => void
  onToggleTheOne: (e: React.MouseEvent) => void
  onToggleBabysit?: (name: string, babysat: boolean) => void
  /** Toggles only (the details view shows the rest in its own columns). */
  compact?: boolean
}) {
  return (
    <div className="flex items-center gap-3 text-xs text-text-muted">
      {!compact && (
        <>
          <span>
            {session.windows} window{session.windows !== 1 ? 's' : ''}
          </span>
          {session.attached && <span className="text-action">attached</span>}
          {!session.workdir && <span className="text-warning">orphan</span>}
        </>
      )}
      <div className="ml-auto flex items-center gap-3">
        <BabysitToggle session={session} babysat={babysat} onToggle={onToggleBabysit} />
        <button
          onClick={onToggleTheOne}
          className={`p-0.5 rounded-[var(--radius-md)] transition-colors ${
            session.theOne ? 'text-amber hover:text-amber/80' : 'text-text-muted hover:text-amber'
          }`}
          title={session.theOne ? 'Starred (click to unstar)' : 'Star session'}
        >
          <Star size={14} fill={session.theOne ? 'currentColor' : 'none'} />
        </button>
        <button
          onClick={onToggleCloud}
          className={`p-0.5 rounded-[var(--radius-md)] transition-colors ${
            session.cloudEnabled
              ? 'text-action hover:text-action/80'
              : cloudAtLimit
                ? 'text-text-muted opacity-40 cursor-not-allowed'
                : 'text-text-muted hover:text-action'
          }`}
          title={
            session.cloudEnabled
              ? 'Cloud enabled (click to disable)'
              : cloudAtLimit
                ? 'Cloud session limit reached'
                : 'Enable cloud access'
          }
        >
          <Cloud size={14} fill={session.cloudEnabled ? 'currentColor' : 'none'} />
        </button>
      </div>
    </div>
  )
}

interface Props {
  session: Session
  onDelete: (name: string, cleanupWorktree?: boolean) => void
  onUpdate: (name: string, updates: SessionUpdate) => void
  onReset: (name: string) => void
  cloudAtLimit?: boolean
  babysat?: boolean
  onToggleBabysit?: (name: string, babysat: boolean) => void
}

export default function SessionCard({
  session,
  onDelete,
  onUpdate,
  onReset,
  cloudAtLimit,
  babysat,
  onToggleBabysit,
}: Props) {
  const navigate = useNavigate()
  const actions = useSessionActions(session, { onDelete, onUpdate, onReset, cloudAtLimit })
  const { isEditing } = actions

  const handleClick = () => {
    if (!isEditing) {
      if (session.paused) {
        onUpdate(session.name, { paused: false })
      }
      navigate(`/session/${session.name}`)
    }
  }

  const displayTitle = session.displayName || session.name
  const showOriginalName = session.displayName && session.displayName !== session.name

  if (isEditing) {
    return (
      <SessionCardEditForm
        sessionName={session.name}
        displayName={session.displayName}
        description={session.description}
        agentProvider={session.agentProvider ?? null}
        tabVisibility={session.tabVisibility ?? null}
        onSave={onUpdate}
        onCancel={actions.stopEditing}
      />
    )
  }

  const status = getSessionStatus(session)
  const colors = statusColorClasses[status.color]

  return (
    <GlassPanel
      hover
      padding="md"
      onClick={handleClick}
      data-testid="session-card-link"
      className={`cursor-pointer ${session.type === 'scratch' ? 'border-dashed border-amber/30' : session.theOne ? 'border-action' : ''} ${session.paused ? 'opacity-50' : ''}`}
    >
      <div className="flex items-start justify-between mb-2">
        <div className="flex items-center gap-2 flex-1 min-w-0">
          <span
            className={`w-2 h-2 rounded-full flex-shrink-0 ${colors.dot} ${status.pulse ? 'animate-pulse' : ''}`}
            title={status.label}
          />
          <div className="flex-1 min-w-0">
            <h3 className="font-semibold text-text-primary truncate flex items-center gap-1.5">
              <span className="truncate">{displayTitle}</span>
              <ScheduledClock jobs={session.scheduled} />
              <UpdateMarker pending={session.updatePending} />
            </h3>
            {showOriginalName && <p className="text-xs text-text-muted truncate">{session.name}</p>}
          </div>
        </div>
        <SessionCardActions
          alive={session.alive}
          paused={session.paused}
          onTogglePaused={actions.onTogglePaused}
          onEdit={actions.onEdit}
          onReset={actions.onReset}
          onDelete={actions.onDelete}
        />
      </div>

      <SessionCardBadges
        type={session.type}
        worktreeBranch={session.worktreeBranch}
        worktreeParentRepo={session.worktreeParentRepo}
        runsOn={session}
        workdir={session.type === 'scratch' ? null : session.workdir}
        description={session.description}
        status={session.status}
      />

      {session.alive && session.idleState && session.idleState !== 'unknown' && (
        <div className={`flex items-center gap-1.5 ${colors.text} text-xs mb-2`}>
          <status.Icon size={14} />
          <span>{status.label}</span>
        </div>
      )}

      <SessionCardFooter
        session={session}
        cloudAtLimit={cloudAtLimit}
        babysat={babysat}
        onToggleCloud={actions.onToggleCloud}
        onToggleTheOne={actions.onToggleTheOne}
        onToggleBabysit={onToggleBabysit}
      />
    </GlassPanel>
  )
}
