import { GitBranch, Bot, Zap } from 'lucide-react'
import { runsOnLabel, type RunsOnFields } from '../utils/runsOn'

interface Props {
  type?: 'direct' | 'worktree' | 'scratch' | 'pr_review'
  worktreeBranch?: string | null
  worktreeParentRepo?: string | null
  runsOn?: RunsOnFields
  workdir?: string | null
  description?: string | null
  status?: string | null
}

export default function SessionCardBadges({
  type,
  worktreeBranch,
  worktreeParentRepo,
  runsOn,
  workdir,
  description,
  status,
}: Props) {
  const runsOnText = runsOn ? runsOnLabel(runsOn) : null
  return (
    <>
      {type === 'scratch' && (
        <div className="flex items-center gap-1.5 mb-1">
          <Zap size={14} className="text-amber" />
          <span className="text-xs text-amber font-medium">Scratch</span>
        </div>
      )}

      {type === 'worktree' && worktreeBranch && (
        <div className="flex items-center gap-1.5 mb-1">
          <GitBranch size={14} className="text-purple" />
          <span className="text-xs text-purple font-mono">{worktreeBranch}</span>
          {worktreeParentRepo && (
            <span className="text-xs text-text-muted">
              from {worktreeParentRepo.split('/').pop()}
            </span>
          )}
        </div>
      )}

      {runsOnText && (
        <div className="flex items-center gap-1.5 mb-1" title="Runs on">
          <Bot size={14} className="text-cyan-400" />
          <span className="text-xs text-cyan-400">{runsOnText}</span>
        </div>
      )}

      {workdir && (
        <p className="text-sm text-text-tertiary font-mono truncate mb-1" title={workdir}>
          {workdir}
        </p>
      )}

      {description && <p className="text-sm text-text-muted truncate mb-1">{description}</p>}

      {status && <p className="text-sm text-action truncate mb-2 italic">{status}</p>}
    </>
  )
}
