import { Clock } from 'lucide-react'

/** Work this Claude scheduled for itself (a soak check-in); a restart would cancel it.
 * One component for the table, the cards and the sidebar, so all three agree. */
export default function ScheduledClock({
  jobs,
  size = 12,
  className = '',
}: {
  jobs?: string[]
  size?: number
  className?: string
}) {
  if (!jobs?.length) return null
  return (
    <span
      data-testid="scheduled-clock"
      className={`shrink-0 inline-flex align-middle text-amber ${className}`}
      title={`Scheduled (a restart would cancel it):\n${jobs.join('\n')}`}
    >
      <Clock size={size} />
    </span>
  )
}
