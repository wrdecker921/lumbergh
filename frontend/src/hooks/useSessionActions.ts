import { useState } from 'react'
import { getApiBase } from '../config'

type ActionSession = {
  name: string
  alive: boolean
  paused?: boolean
  type?: 'direct' | 'worktree' | 'scratch' | 'pr_review'
  workdir: string | null
  cloudEnabled?: boolean
  theOne?: boolean
}

type Update = { paused?: boolean; cloudEnabled?: boolean; theOne?: boolean }

export async function confirmDeleteSession(
  session: Pick<ActionSession, 'name' | 'type' | 'workdir'>,
  onDelete: (name: string, cleanupWorktree?: boolean) => void
) {
  if (session.type === 'worktree') {
    let dirty = false
    try {
      const res = await fetch(`${getApiBase()}/sessions/${session.name}/git/status`)
      if (res.ok) {
        const data = await res.json()
        dirty = data.files && data.files.length > 0
      }
    } catch {
      // If we can't check, proceed with caution
    }

    const msg = dirty
      ? `Delete session "${session.name}" and its worktree?\n\n` +
        `WARNING: This worktree has uncommitted changes that will be lost.\n` +
        `${session.workdir}`
      : `Delete session "${session.name}" and its worktree?\n\n${session.workdir}`

    if (confirm(msg)) {
      onDelete(session.name, true)
    }
  } else {
    if (confirm(`Delete session "${session.name}"?`)) {
      onDelete(session.name)
    }
  }
}

/** The per-session actions a dashboard card or details row offers, shared so both
 * views behave identically: delete (with the worktree check), reset, pause/resume,
 * cloud, star, and edit. */
export function useSessionActions(
  session: ActionSession,
  {
    onDelete,
    onUpdate,
    onReset,
    cloudAtLimit,
  }: {
    onDelete: (name: string, cleanupWorktree?: boolean) => void
    onUpdate: (name: string, updates: Update) => void
    onReset: (name: string) => void
    cloudAtLimit?: boolean
  }
) {
  const [isEditing, setIsEditing] = useState(false)
  const stop = (e: React.MouseEvent) => e.stopPropagation()

  return {
    isEditing,
    stopEditing: () => setIsEditing(false),
    onEdit: (e: React.MouseEvent) => {
      stop(e)
      setIsEditing(true)
    },
    onDelete: async (e: React.MouseEvent) => {
      stop(e)
      await confirmDeleteSession(session, onDelete)
    },
    onReset: (e: React.MouseEvent) => {
      stop(e)
      if (
        confirm(
          `⚠️ Reset "${session.name}"?\n\nThis will:\n• Close ALL tmux windows and terminals\n• Kill any running processes\n• Start a fresh agent session\n\nAny unsaved work will be lost!`
        )
      ) {
        onReset(session.name)
      }
    },
    onTogglePaused: (e: React.MouseEvent) => {
      stop(e)
      // Dead sessions can only be restarted (resume recreates the tmux session).
      onUpdate(session.name, { paused: session.alive && !session.paused })
    },
    onToggleCloud: (e: React.MouseEvent) => {
      stop(e)
      if (!session.cloudEnabled && cloudAtLimit) return
      onUpdate(session.name, { cloudEnabled: !session.cloudEnabled })
    },
    onToggleTheOne: (e: React.MouseEvent) => {
      stop(e)
      onUpdate(session.name, { theOne: !session.theOne })
    },
  }
}
