import { MessageSquareWarning } from 'lucide-react'
import { useGripes } from '../hooks/useGripes'

/** Header button, next to the megaphone: opens and closes the gripes panel, and shows how
 * many gripes wait for him. Nothing on a machine that doesn't keep them. */
export default function GripesButton({ iconSize = 14 }: { iconSize?: number }) {
  const { local, count, open, setOpen } = useGripes()
  if (!local) return null
  const label = count > 0 ? `Gripes: ${count} waiting on you` : 'Gripes'
  return (
    <button
      onClick={() => setOpen(!open)}
      title={label}
      aria-label={label}
      aria-expanded={open}
      data-testid="gripes-btn"
      data-track={open ? undefined : 'gripe.panel'}
      className={`relative w-8 h-8 rounded-[var(--radius-md)] hover:bg-control-bg-hover flex items-center justify-center hover:text-text-primary transition-colors cursor-pointer ${
        open ? 'bg-control-bg-hover text-text-primary' : 'bg-control-bg text-text-tertiary'
      }`}
    >
      <MessageSquareWarning size={iconSize} />
      {count > 0 && (
        <span
          className="absolute -top-1 -right-1 min-w-4 h-4 px-1 rounded-full bg-action text-white text-[10px] leading-4 font-semibold text-center"
          data-testid="gripes-count"
        >
          {count}
        </span>
      )}
    </button>
  )
}
