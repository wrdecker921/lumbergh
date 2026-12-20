import type { PrQueue, QueueItem } from '../hooks/usePrQueue'

const STATE: Record<QueueItem['state'], { words: string; cls: string }> = {
  queued: { words: 'queued', cls: 'border-border-default text-text-secondary' },
  first_pass: { words: 'first pass…', cls: 'border-border-default text-text-secondary' },
  opinion: { words: 'second opinion…', cls: 'border-border-default text-text-secondary' },
  asking: { words: 'needs you', cls: 'border-warning text-text-primary' },
  ready: { words: 'ready for you', cls: 'border-success text-text-primary' },
  failed: { words: 'failed', cls: 'border-danger text-text-primary' },
}

/** Where a queued PR stands, in one small tag. */
export function QueueTag({ item }: { item: QueueItem }) {
  const s = STATE[item.state]
  return (
    <span
      className={`px-1.5 py-0.5 rounded border ${s.cls}`}
      data-testid={`pr-queue-state-${item.number}`}
    >
      {s.words}
    </span>
  )
}

const BTN =
  'px-2 py-0.5 rounded border border-border-default text-text-secondary hover:text-text-primary hover:bg-control-bg-hover'

/** What can be done with a queued PR now: open its session, try again, or take it off. */
export function QueueButtons({ item, queue }: { item: QueueItem; queue: PrQueue }) {
  const { number: n, state, session } = item
  const cancel = state === 'queued' || state === 'opinion'
  return (
    <>
      {session && queue.open && state !== 'opinion' && (
        <button
          onClick={() => queue.open?.(session)}
          data-testid={`pr-queue-open-${n}`}
          data-track="pr.queue_open"
          className="px-2.5 py-0.5 rounded border border-action bg-action/25 text-text-primary font-medium hover:bg-action/40"
        >
          Open
        </button>
      )}
      {state === 'failed' && (
        <button
          onClick={() => void queue.act(n, 'retry')}
          data-testid={`pr-queue-retry-${n}`}
          data-track="pr.queue_retry"
          className={BTN}
        >
          Retry
        </button>
      )}
      {state !== 'first_pass' && (
        <button
          onClick={() => void queue.act(n, 'done')}
          title={
            session
              ? 'Closes this PR’s review session. The saved review stays.'
              : 'Takes this PR off the queue.'
          }
          data-testid={`pr-queue-done-${n}`}
          data-track="pr.queue_done"
          className={BTN}
        >
          {cancel ? 'Cancel' : 'Done'}
        </button>
      )}
    </>
  )
}

/** Queued PRs the list no longer shows (merged or closed since), so they can still be
 * opened and finished. */
export function QueueLeftovers({ queue, shown }: { queue: PrQueue; shown: Set<number> }) {
  const left = [...queue.items.values()].filter((i) => !shown.has(i.number))
  if (left.length === 0) return null
  return (
    <ul data-testid="prs-queue-leftovers">
      {left.map((i) => (
        <li key={i.number} className="px-3 py-2 border-b border-border-subtle text-xs">
          <div className="flex items-center gap-1.5 whitespace-nowrap">
            <span className="flex-1 min-w-0 truncate text-text-primary">
              #{i.number} {i.title}
            </span>
            <QueueTag item={i} />
            <QueueButtons item={i} queue={queue} />
          </div>
          {i.note && <p className="mt-1 text-text-secondary">{i.note}</p>}
        </li>
      ))}
    </ul>
  )
}
