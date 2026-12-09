/** Claude Code installed an update this session hasn't restarted onto yet. One marker
 * for the sidebar, the table and the cards. */
export default function UpdateMarker({
  pending,
  className = '',
}: {
  pending?: boolean
  className?: string
}) {
  if (!pending) return null
  return (
    <span
      data-testid="update-pending"
      className={`shrink-0 text-[11px] text-warning ${className}`}
      title="Claude Code update installed: restart to apply (… → Restart Claude, or the ↻ in the header for all idle sessions)"
    >
      ↻
    </span>
  )
}
