import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Megaphone, X } from 'lucide-react'
import { getApiBase } from '../config'
import Modal from './ui/Modal'
import { IMAGE_TYPES, MAX_IMAGES, pickImages } from '../utils/gripeImages'

type Result = { kind: 'sent' } | { kind: 'saved' } | { kind: 'error'; text: string }

/** Whether this machine has the gripe button (backend: ~/.config/lumbergh/gripe.json). */
function useGripeEnabled(): boolean {
  const [enabled, setEnabled] = useState(false)
  useEffect(() => {
    let gone = false
    fetch(`${getApiBase()}/gripe`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => !gone && setEnabled(Boolean(d?.enabled)))
      .catch(() => {})
    return () => {
      gone = true
    }
  }, [])
  return enabled
}

/** A small header button that sends a gripe about Lumbergh: text plus pictures. Shows
 * nothing on a machine without the gripe config. */
export default function GripeButton({ iconSize = 14 }: { iconSize?: number }) {
  const enabled = useGripeEnabled()
  const [open, setOpen] = useState(false)
  if (!enabled) return null
  return (
    <>
      <button
        onClick={() => setOpen(true)}
        title="Gripe about Lumbergh"
        aria-label="Gripe about Lumbergh"
        data-testid="gripe-btn"
        className="w-8 h-8 rounded-[var(--radius-md)] bg-control-bg hover:bg-control-bg-hover flex items-center justify-center text-text-tertiary hover:text-text-primary transition-colors cursor-pointer"
      >
        <Megaphone size={iconSize} />
      </button>
      {/* On document.body: a header with a backdrop blur would otherwise hold the
          full-screen form inside its own box. */}
      {open && createPortal(<GripeForm onClose={() => setOpen(false)} />, document.body)}
    </>
  )
}

function GripeForm({ onClose }: { onClose: () => void }) {
  const [note, setNote] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<Result | null>(null)
  const picker = useRef<HTMLInputElement>(null)
  const urls = useRef(new Map<File, string>())

  useEffect(() => {
    const made = urls.current
    return () => made.forEach((u) => URL.revokeObjectURL(u))
  }, [])
  const urlFor = (f: File) => {
    let u = urls.current.get(f)
    if (!u) {
      u = URL.createObjectURL(f)
      urls.current.set(f, u)
    }
    return u
  }

  const add = (incoming: Iterable<File>) => {
    const next = pickImages(files, incoming)
    setFiles(next.files)
    setProblem(next.problem)
  }

  const send = async () => {
    setBusy(true)
    setProblem(null)
    const form = new FormData()
    form.append('note', note)
    form.append('page', `${window.location.pathname}${window.location.search}`)
    files.forEach((f) => form.append('images', f))
    try {
      const r = await fetch(`${getApiBase()}/gripe`, { method: 'POST', body: form })
      const d = await r.json().catch(() => ({}))
      if (!r.ok) setResult({ kind: 'error', text: d.detail ?? `HTTP ${r.status}` })
      else setResult({ kind: d.sent ? 'sent' : 'saved' })
    } catch {
      setResult({ kind: 'error', text: 'Could not reach Lumbergh.' })
    } finally {
      setBusy(false)
    }
  }

  const done = result && result.kind !== 'error'
  return (
    <Modal
      open
      onClose={onClose}
      title="Gripe about Lumbergh"
      backdrop="clear"
      closeOnBackdrop={false}
      draggable
      footer={
        done ? (
          <button
            onClick={onClose}
            className="px-3 py-1.5 rounded bg-control-bg hover:bg-control-bg-hover text-sm"
          >
            Close
          </button>
        ) : (
          <button
            onClick={send}
            disabled={busy || (!note.trim() && files.length === 0)}
            data-testid="gripe-send"
            className="px-3 py-1.5 rounded bg-action text-white text-sm hover:opacity-90 disabled:opacity-50"
          >
            {busy ? 'Sending…' : 'Send'}
          </button>
        )
      }
    >
      {done ? (
        <p className="text-sm text-text-primary" data-testid="gripe-result">
          {result.kind === 'sent'
            ? 'Sent. It will turn into a ticket on the desktop.'
            : "Saved. The desktop can't be reached right now; it will be sent when it can."}
        </p>
      ) : (
        <div
          className="space-y-3"
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault()
            add(e.dataTransfer.files)
          }}
        >
          <textarea
            value={note}
            onChange={(e) => setNote(e.target.value)}
            onPaste={(e) => {
              const pasted = [...e.clipboardData.files]
              if (pasted.length) {
                e.preventDefault()
                add(pasted)
              }
            }}
            autoFocus
            rows={4}
            maxLength={5000}
            placeholder="What bugged you? Paste or drop screenshots here too."
            data-testid="gripe-note"
            className="w-full p-2 rounded bg-bg-sunken border border-border-default text-sm text-text-primary"
          />
          <div className="flex flex-wrap items-center gap-2">
            {files.map((f, i) => (
              <span key={urlFor(f)} className="relative">
                <img
                  src={urlFor(f)}
                  alt={`Picture ${i + 1}`}
                  className="h-14 w-20 object-cover rounded border border-border-default"
                />
                <button
                  onClick={() => setFiles(files.filter((x) => x !== f))}
                  aria-label={`Remove picture ${i + 1}`}
                  className="absolute -top-1.5 -right-1.5 w-4 h-4 rounded-full bg-bg-elevated text-text-secondary flex items-center justify-center"
                >
                  <X size={10} />
                </button>
              </span>
            ))}
            {files.length < MAX_IMAGES && (
              <button
                onClick={() => picker.current?.click()}
                className="px-2 py-1 rounded bg-control-bg hover:bg-control-bg-hover text-xs text-text-secondary"
              >
                Add picture
              </button>
            )}
            <input
              ref={picker}
              type="file"
              accept={IMAGE_TYPES.join(',')}
              multiple
              hidden
              data-testid="gripe-picker"
              onChange={(e) => {
                add(e.target.files ?? [])
                e.target.value = ''
              }}
            />
          </div>
          <p className="text-xs text-text-tertiary">
            Sends only what you type and the pictures you add, plus this page's address.
          </p>
          {(problem || result?.kind === 'error') && (
            <p className="text-xs text-danger" role="alert">
              {result?.kind === 'error' ? result.text : problem}
            </p>
          )}
        </div>
      )}
    </Modal>
  )
}
