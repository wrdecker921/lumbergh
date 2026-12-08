import { useEffect, useState } from 'react'
import { RotateCw } from 'lucide-react'
import Button from './ui/Button'
import { getApiBase } from '../config'
import { SHOWN_CONTROLS } from '../utils/uiTrim'

/** Light restart: the agent quits with /exit and comes back with --continue in the
 * same window, keeping the conversation and every other window running. Picks up
 * an installed Claude Code update ("restart to apply"). Hidden when the server
 * can't do it (older server) and disabled, with the reason, when this session's
 * agent can't be restarted this way (e.g. it runs remote control). */
export default function RestartClaudeButton({
  sessionName,
  onDone,
}: {
  sessionName: string
  onDone: () => void
}) {
  const [status, setStatus] = useState<{
    available: boolean
    reason: string | null
    scheduled: string[]
  } | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!SHOWN_CONTROLS.restartClaudeButton) return
    let cancelled = false
    fetch(`${getApiBase()}/sessions/${encodeURIComponent(sessionName)}/restart-agent`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!cancelled && data)
          setStatus({
            available: !!data.available,
            reason: data.reason,
            scheduled: data.scheduled ?? [],
          })
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [sessionName])

  if (!SHOWN_CONTROLS.restartClaudeButton || !status) return null

  const onClick = async () => {
    const pending = status.scheduled
    const warning = pending.length
      ? `\n\nThis session has scheduled work that a restart would CANCEL:\n${pending
          .map((p) => `  - ${p}`)
          .join('\n')}\n\nAsk it to schedule them again afterwards if you still want them.`
      : ''
    if (
      !confirm(
        'Restart Claude in this session?\n\nIt quits and resumes the same conversation (picks up an installed update). Other windows keep running.' +
          warning
      )
    )
      return
    setBusy(true)
    try {
      const res = await fetch(
        `${getApiBase()}/sessions/${encodeURIComponent(sessionName)}/restart-agent${
          pending.length ? '?confirm=true' : ''
        }`,
        { method: 'POST' }
      )
      if (!res.ok) {
        const data = await res.json().catch(() => ({}))
        alert(`Restart didn't happen: ${data.detail ?? res.status}`)
      } else {
        onDone()
      }
    } catch {
      alert("Restart didn't happen: the server could not be reached")
    } finally {
      setBusy(false)
    }
  }

  return (
    <Button
      variant="secondary"
      size="sm"
      onClick={onClick}
      disabled={!status.available || busy}
      data-testid="restart-claude"
      title={
        status.available
          ? 'Restart Claude: quit and resume this conversation, other windows untouched'
          : `Can't restart here: ${status.reason}`
      }
    >
      <RotateCw size={14} />
      {busy ? 'Restarting…' : 'Restart Claude'}
    </Button>
  )
}
