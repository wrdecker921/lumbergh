import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Megaphone, X } from 'lucide-react'
import { getApiBase } from '../config'
import { useGripes } from '../hooks/useGripes'
import Modal from './ui/Modal'
import { IMAGE_TYPES, MAX_IMAGES, pickImages } from '../utils/gripeImages'

type Result = { kind: 'saved' } | { kind: 'error'; text: string }

export const GRIPE_KEY = 'Alt+G'

/** Alt+G opens the gripe form from anywhere on the page, the terminal included (xterm
 * declines the chord: terminalChords). By physical key, so Option+G on a Mac (which types
 * a glyph) works too. Not on a phone-width page, nor when another button got it first. */
function useGripeKey(enabled: boolean, open: () => void) {
  useEffect(() => {
    if (!enabled) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.code !== 'KeyG') return
      if (e.defaultPrevented) return // one form, even with two buttons on the page
      if (window.matchMedia && !window.matchMedia('(min-width: 768px)').matches) return
      e.preventDefault()
      open()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [enabled, open])
}

/** A small header button that sends a gripe about Lumbergh: text plus pictures. Shows
 * nothing on a machine without the gripe config. */
export default function GripeButton({ iconSize = 14 }: { iconSize?: number }) {
  const { enabled, local, pending } = useGripes()
  const [open, setOpen] = useState(false)
  const before = useRef<HTMLElement | null>(null) // where he was typing when the key came
  const openByKey = useCallback(() => {
    const note = document.querySelector<HTMLTextAreaElement>('[data-gripe-note]')
    if (note) {
      note.focus() // already open behind a click elsewhere: back to the note
      return
    }
    before.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    setOpen(true)
  }, [])
  useGripeKey(enabled, openByKey)
  const close = useCallback(() => {
    setOpen(false)
    // Back to where he was typing (a terminal, say), unless he has gone somewhere else.
    const was = before.current
    before.current = null
    requestAnimationFrame(() => {
      const at = document.activeElement
      if (was?.isConnected && (!at || at === document.body)) was.focus({ preventScroll: true })
    })
  }, [])
  if (!enabled) return null
  const waiting = local ? 0 : pending
  const label = waiting
    ? `Gripe about Lumbergh (${waiting} waiting to send) - ${GRIPE_KEY}`
    : `Gripe about Lumbergh - ${GRIPE_KEY}`
  return (
    <>
      <button
        onClick={() => {
          before.current = null
          setOpen(true)
        }}
        title={label}
        aria-label={label}
        data-testid="gripe-btn"
        data-track="gripe.megaphone"
        className="relative w-8 h-8 rounded-[var(--radius-md)] bg-control-bg hover:bg-control-bg-hover flex items-center justify-center text-text-tertiary hover:text-text-primary transition-colors cursor-pointer"
      >
        <Megaphone size={iconSize} />
        {waiting > 0 && (
          <span
            className="absolute -top-1 -right-1 min-w-4 h-4 px-1 rounded-full bg-control-bg-hover text-text-secondary text-[10px] leading-4 text-center"
            data-testid="gripe-waiting"
          >
            {waiting}
          </span>
        )}
      </button>
      {/* On document.body: a header with a backdrop blur would otherwise hold the
          full-screen form inside its own box. */}
      {open && createPortal(<GripeForm onClose={close} />, document.body)}
    </>
  )
}

/** Off the desktop: where it goes, and how the ones before it are doing. */
function AwayNotes() {
  const { pending, refused } = useGripes()
  return (
    <div className="space-y-1 text-xs" data-testid="gripe-away">
      <p className="text-text-primary">
        Your words and pictures go to your desktop at home. Keep work screens out of pictures.
      </p>
      {pending > 0 && (
        <p className="text-text-tertiary">
          {pending} waiting to send. Tried again every 15 minutes.
        </p>
      )}
      {refused && (
        <p className="text-text-tertiary">The desktop turned one down lately: {refused}</p>
      )}
    </div>
  )
}

function GripeForm({ onClose }: { onClose: () => void }) {
  const { local, look } = useGripes()
  const [note, setNote] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<Result | null>(null)
  const picker = useRef<HTMLInputElement>(null)
  const urls = useRef(new Map<File, string>())
  const onScreen = useRef(true)

  // Escape closes this form only: caught first, so a full-screen view under it (a diff, a
  // review) stays open.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.stopImmediatePropagation()
      e.preventDefault()
      onClose()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])

  useEffect(() => {
    const made = urls.current
    onScreen.current = true
    return () => {
      onScreen.current = false
      made.forEach((u) => URL.revokeObjectURL(u))
    }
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
  const addRef = useRef(add)
  addRef.current = add

  // While the form is open, a pasted picture is its own, wherever the cursor is (the note,
  // the Add picture button, anywhere on the page). Caught on the way down, before the page's
  // own paste handler, which then leaves it alone (it skips a paste already taken).
  useEffect(() => {
    const take = (e: ClipboardEvent) => {
      const pasted = [...(e.clipboardData?.files ?? [])]
      if (!pasted.length) return
      e.preventDefault()
      addRef.current(pasted)
    }
    window.addEventListener('paste', take, true)
    return () => window.removeEventListener('paste', take, true)
  }, [])

  const canSend = !busy && (note.trim() !== '' || files.length > 0)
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
      else if (!d.sent) setResult({ kind: 'saved' })
      // Closed by hand while sending: a form opened since then is a new draft, so leave it.
      else if (onScreen.current) onClose()
      look()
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
            disabled={!canSend}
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
          Waiting to send: it did not get through to the desktop yet. It is kept here and tried
          again every 15 minutes.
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
          {!local && <AwayNotes />}
          <textarea
            value={note}
            onChange={(e) => setNote(e.target.value)}
            onKeyDown={(e) => {
              // Ctrl+Enter (Cmd+Enter on a Mac) sends, as in Claude; plain Enter is a new line.
              if (e.key !== 'Enter' || !(e.ctrlKey || e.metaKey)) return
              e.preventDefault()
              if (canSend) void send()
            }}
            autoFocus
            data-gripe-note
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
