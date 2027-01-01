import { useState } from 'react'
import { getApiBase } from '../config'

/** What a review loop's card adds to ask for an answer (backend routers/review._loop_view). */
export interface LoopAsk {
  session: string
  /** Why it waits for you; null when it does not. */
  asks?: string | null
  /** You stopped it: a go or a pivot still carries it on. */
  parked?: boolean
  open?: { id: string | null; severity: string | null; text: string }[]
  /** The change's cost cap has no room for a review: the least new cap a go must give. */
  needs_cap?: number | null
  /** Its one raise is spent: with needs_cap the server refuses any go. */
  cap_used?: boolean
  /** Lumbergh's page with the change's diff. */
  diff?: string | null
}

/** The most a cost cap can be: MAX_COST in backend/lumbergh/review_loop.py. */
const MAX_CAP = 20

type Answer = 'go' | 'stop' | 'pivot'

async function send(
  session: string,
  answer: Answer,
  note: string,
  cap: number | null
): Promise<string | null> {
  let res: Response
  try {
    res = await fetch(`${getApiBase()}/sessions/${encodeURIComponent(session)}/answer`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ answer, note: note.trim() || null, ...(cap ? { cap } : {}) }),
    })
  } catch {
    return 'could not reach Lumbergh (is the server running?)'
  }
  if (res.ok) return null
  const data = await res.json().catch(() => ({}))
  return data.detail?.error ?? `${res.status}`
}

const suggestedCap = (least: number | null | undefined) =>
  least ? String(Math.min(Math.ceil(least), MAX_CAP)) : ''

/** Why no go can pay for another review: the server would refuse any cap. */
function noMoneyWhy(loop: LoopAsk): string | null {
  if (loop.needs_cap == null) return null
  if (loop.cap_used) return 'The cost cap is used up and was raised once already'
  if (loop.needs_cap <= MAX_CAP) return null
  return `Another review needs a cost cap of more than the $${MAX_CAP} there can be`
}

/** A loop that stopped and waits for you: what is open, the diff, and go, stop or pivot.
 * This (or `lb answer`) is the only thing that moves it on; typing in the session is not. */
export function LoopAnswer({ loop, onAnswered }: { loop: LoopAsk; onAnswered: () => void }) {
  const [note, setNote] = useState('')
  const [cap, setCap] = useState(suggestedCap(loop.needs_cap))
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  if (!loop.asks && !loop.parked) return null
  const open = loop.open ?? []
  const noMoney = noMoneyWhy(loop)
  const answer = async (what: Answer) => {
    setBusy(true)
    setProblem(null)
    const why = await send(loop.session, what, note, what === 'go' ? Number(cap) || null : null)
    setBusy(false)
    if (why) setProblem(why)
    else onAnswered()
  }
  const button = (what: Answer, label: string, title: string, look: string, off = false) => (
    <button
      onClick={() => void answer(what)}
      disabled={busy || off}
      title={title}
      className={`px-3 py-1.5 rounded disabled:opacity-50 ${look}`}
    >
      {label}
    </button>
  )
  return (
    <div
      className="mb-3 rounded border border-warning p-3 space-y-2 text-sm"
      data-testid="loop-answer"
    >
      <p className="text-text-primary">
        {loop.asks ?? 'You stopped this loop. Go or pivot carries it on.'}
      </p>
      {open.length > 0 && (
        <ul className="text-xs text-text-secondary space-y-0.5" data-testid="loop-answer-open">
          {open.map((f, i) => (
            <li key={i}>
              {f.id && <span className="font-mono">{f.id} </span>}
              {f.severity && <span className="text-warning">{f.severity} </span>}
              {f.text}
            </li>
          ))}
        </ul>
      )}
      {loop.diff && (
        <a href={loop.diff} className="text-xs text-action underline">
          Open the diff
        </a>
      )}
      <textarea
        value={note}
        onChange={(e) => setNote(e.target.value)}
        maxLength={2000}
        aria-label="Note with your answer"
        placeholder="Note for the session (a pivot needs one: what the goal is now)"
        className="w-full h-16 p-2 rounded bg-bg-sunken border border-border-default text-text-primary"
      />
      {noMoney && (
        <p className="text-xs text-text-secondary">
          {noMoney}, so Go is off. Start a loop by hand to review with limits of its own.
        </p>
      )}
      {loop.needs_cap != null && !noMoney && (
        <label className="flex items-center gap-1 text-xs text-text-secondary">
          Go raises this change's cost cap, once, to $
          <input
            type="number"
            min={loop.needs_cap}
            max={MAX_CAP}
            step={0.5}
            value={cap}
            onChange={(e) => setCap(e.target.value)}
            aria-label="New cost cap"
            className="w-16 px-1 py-0.5 rounded bg-bg-sunken border border-border-default text-text-primary"
          />
          (at least ${loop.needs_cap.toFixed(2)})
        </label>
      )}
      {problem && (
        <p role="alert" className="text-xs text-danger">
          {problem}
        </p>
      )}
      <div className="flex justify-end gap-2">
        {loop.asks &&
          button(
            'stop',
            'Stop',
            'Park it: nothing runs until you say go or pivot',
            'bg-control-bg hover:bg-control-bg-hover'
          )}
        {button(
          'pivot',
          'Pivot',
          'Send the note to the session as the new goal',
          'bg-control-bg hover:bg-control-bg-hover',
          !note.trim()
        )}
        {button(
          'go',
          'Go',
          'The loop carries on where it stopped',
          'bg-action text-white hover:opacity-90',
          !!noMoney
        )}
      </div>
    </div>
  )
}
