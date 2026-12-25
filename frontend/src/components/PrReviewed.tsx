import { useEffect, useState } from 'react'
import MarkdownPreview from '@uiw/react-markdown-preview'
import { X } from 'lucide-react'
import { getApiBase } from '../config'
import { enc, getJson } from '../utils/reviewApi'
import { useTheme } from '../hooks/useTheme'

/** Lumbergh's last saved review of a PR, as the PR list gives it. */
export interface Reviewed {
  at: string | null
  /** The verdict in a word or two, or null when the review gave none we know. */
  verdict: string | null
  /** Whether the verdict is the second opinion's; else only a first pass ran. */
  second: boolean
  /** New commits since: the commit reviewed and the one it is at now. */
  moved: { reviewed: string; now: string } | null
}

function when(iso: string | null): string {
  const days = iso ? Math.floor((Date.now() - Date.parse(iso)) / 86_400_000) : 0
  return days < 1 ? 'today' : `${days}d ago`
}

function words(r: Reviewed): string {
  const what = `${r.second ? 'reviewed' : 'first pass'} ${when(r.at)}`
  return r.verdict ? `${what}: ${r.verdict}` : what
}

/** On a PR's row: when Lumbergh reviewed it and what came out. Opens that review. */
export function ReviewedTag({
  n,
  reviewed,
  sessionName,
}: {
  n: number
  reviewed: Reviewed
  sessionName: string
}) {
  const [open, setOpen] = useState(false)
  return (
    <>
      {reviewed.moved && (
        <span
          className="px-1.5 py-0.5 rounded border border-warning text-text-primary"
          title={`Reviewed at ${reviewed.moved.reviewed}, now at ${reviewed.moved.now}`}
          data-testid={`pr-moved-${n}`}
        >
          new commits since
        </span>
      )}
      <button
        onClick={() => setOpen(true)}
        title="Open the saved review"
        data-testid={`pr-reviewed-${n}`}
        data-track="pr.reviewed_open"
        className="px-1.5 py-0.5 rounded border border-border-default text-text-secondary hover:text-text-primary hover:bg-control-bg-hover"
      >
        {words(reviewed)}
      </button>
      {open && (
        <SavedReview
          n={n}
          title={words(reviewed)}
          sessionName={sessionName}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  )
}

const MARKDOWN = (
  'p h1 h2 h3 h4 h5 h6 ul ol li code pre em strong del a blockquote hr br ' +
  'table thead tbody tr th td span'
).split(' ')

/** Someone else's words are in there (the PR's own description): what markdown itself makes and
 * nothing more, so no pictures, frames, forms or scripts of theirs, and only web links. */
function Text({ source }: { source: string }) {
  const { theme } = useTheme()
  return (
    <MarkdownPreview
      source={source}
      allowedElements={MARKDOWN}
      unwrapDisallowed
      wrapperElement={{ 'data-color-mode': theme }}
      disableCopy
      // The HTML steps of this library would turn a comment in the text into a style.
      skipHtml={false}
      pluginsFilter={(kind, plugins) => (kind === 'rehype' ? [] : plugins)}
      urlTransform={(url) => (/^(https?:|#)/i.test(url) ? url : '')}
      style={{ background: 'transparent', fontSize: 14 }}
    />
  )
}

function SavedReview({
  n,
  title,
  sessionName,
  onClose,
}: {
  n: number
  title: string
  sessionName: string
  onClose: () => void
}) {
  const [saved, setSaved] = useState<Record<string, unknown> | null>(null)
  useEffect(() => {
    let gone = false
    void getJson(`${getApiBase()}/sessions/${enc(sessionName)}/prs/${n}/reviewed`).then(
      (d) => !gone && setSaved(d)
    )
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', esc)
    return () => {
      gone = true
      document.removeEventListener('keydown', esc)
    }
  }, [n, sessionName, onClose])
  const text = (k: string) => (typeof saved?.[k] === 'string' ? (saved[k] as string) : '')
  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4 whitespace-normal"
      onClick={(e) => e.target === e.currentTarget && onClose()}
      data-testid="saved-review"
    >
      <div className="bg-bg-surface border border-border-default rounded-lg w-full max-w-4xl max-h-full flex flex-col text-sm text-text-primary">
        <div className="flex items-center gap-2 px-4 py-2 border-b border-border-default">
          <span className="font-medium">
            #{n} · {title}
          </span>
          <button
            onClick={onClose}
            className="ml-auto p-1 text-text-tertiary hover:text-text-primary"
            title="Close (Esc)"
            aria-label="Close"
          >
            <X size={18} />
          </button>
        </div>
        <div className="flex-1 min-h-0 overflow-y-auto px-4 py-3">
          {!saved && <p className="text-text-tertiary">Loading…</p>}
          {text('detail') && <p className="text-danger">{text('detail')}</p>}
          {text('answer') && (
            <>
              <h3 className="mb-2 font-semibold">Second opinion</h3>
              <Text source={text('answer')} />
            </>
          )}
          {text('review') && (
            <>
              <h3 className="mt-6 mb-2 font-semibold">First pass</h3>
              <Text source={text('review')} />
            </>
          )}
          {text('path') && (
            <p className="mt-3 text-xs text-text-muted break-all">Saved: {text('path')}</p>
          )}
        </div>
      </div>
    </div>
  )
}
