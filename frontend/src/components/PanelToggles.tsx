import { PanelLeft, PanelRight, Scan } from 'lucide-react'

/** Desktop terminal-header buttons: show/hide the session explorer, the right
 * panel, or both (focus). */
export default function PanelToggles({
  sessions,
  files,
  focused,
  onSessions,
  onFiles,
  onFocus,
}: {
  sessions: boolean
  files: boolean
  focused: boolean
  onSessions: () => void
  onFiles: () => void
  onFocus: () => void
}) {
  const btn = (on: boolean) =>
    `flex items-center gap-1 px-1.5 py-0.5 rounded text-xs transition-colors ${
      on
        ? 'bg-control-bg-hover text-text-primary'
        : 'text-text-tertiary hover:text-text-secondary hover:bg-control-bg'
    }`
  return (
    <div className="flex items-center gap-0.5 shrink-0" data-testid="panel-toggles">
      <button
        onClick={onSessions}
        className={btn(sessions)}
        title={sessions ? 'Hide sessions sidebar' : 'Show sessions sidebar'}
      >
        <PanelLeft size={13} />
        Sessions
      </button>
      <button
        onClick={onFiles}
        className={btn(files)}
        title={files ? 'Hide side panel' : 'Show side panel'}
      >
        <PanelRight size={13} />
        Files
      </button>
      <button
        onClick={onFocus}
        className={btn(focused)}
        title={focused ? 'Exit focus (Alt+Z)' : 'Focus: hide both sides (Alt+Z)'}
      >
        <Scan size={13} />
        Focus
      </button>
      <div className="w-px h-4 bg-border-subtle mx-1" />
    </div>
  )
}
