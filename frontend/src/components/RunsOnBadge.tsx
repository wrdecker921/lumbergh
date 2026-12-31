import { Bot } from 'lucide-react'

/** What the open session runs on, in its terminal header (QUA-342). */
export default function RunsOnBadge({ label }: { label: string }) {
  return (
    <span
      className="min-w-0 max-w-[14rem] flex items-center gap-1 text-xs text-cyan-400"
      title={`Runs on ${label}`}
      data-testid="runs-on"
    >
      <Bot size={12} className="shrink-0" />
      <span className="truncate">{label}</span>
    </span>
  )
}
