import { getApiBase } from '../config'

/** The picture in a paste, or null when the paste is xterm's to handle.
 *
 * Text wins when both are there: a copied spreadsheet range or a dictation tool can bring
 * a picture along, and what was meant is the words. */
export function pastedPicture(data: DataTransfer | null): File | null {
  if (!data || data.getData('text/plain')) return null
  for (const item of data.items) {
    if (item.type.startsWith('image/')) return item.getAsFile()
  }
  return null
}

/** Hand pictures pasted into the terminal to `take`; returns a function that stops it.
 * `nothing` hears of a paste that brought neither text nor a file, which would otherwise
 * look like a dead key: a screenshot that never reached this machine's clipboard, or one
 * pasted with Ctrl+Shift+V, for which Chrome hands the page only text.
 *
 * xterm's own paste listeners read only text and stop the event there, so a picture is
 * dropped without a trace and the page's Shared upload never sees it. Hence the capture
 * phase: this runs on the way down, before xterm. */
export function onPicturePaste(
  element: HTMLElement,
  take: (picture: File) => void,
  nothing?: () => void
): () => void {
  const onPaste = (event: ClipboardEvent) => {
    if (event.defaultPrevented) return
    const data = event.clipboardData
    const picture = pastedPicture(data)
    if (!picture) {
      if (data && !data.items.length) nothing?.()
      return
    }
    event.preventDefault()
    event.stopPropagation()
    take(picture)
  }
  element.addEventListener('paste', onPaste, true)
  return () => element.removeEventListener('paste', onPaste, true)
}

/** Long enough for a big screenshot from a phone; short enough that a hung one gets said. */
const UPLOAD_TIMEOUT_MS = 60_000
const SEND_TIMEOUT_MS = 10_000

/** Save a picture to the Shared folder; resolves to its full path on the server, which is
 * the machine the sessions run on. */
export async function uploadPicture(picture: File): Promise<string> {
  const body = new FormData()
  body.append('file', picture)
  const res = await fetch(`${getApiBase()}/shared/upload`, {
    method: 'POST',
    body,
    signal: AbortSignal.timeout(UPLOAD_TIMEOUT_MS),
  })
  if (!res.ok) throw new Error(`Upload failed (${res.status})`)
  const { path } = (await res.json()) as { path: string }
  return path
}

/** Paste a picture's path into the session, without Enter. As a paste, because Claude Code
 * turns a pasted path into an [Image #1] of its own; the space keeps the path apart from
 * what is typed next in anything that does not.
 *
 * Over HTTP, not the terminal socket: a socket that dropped during the upload would swallow
 * the path without a word, and the server knows for sure whether tmux is in copy-mode. */
async function pastePath(sessionName: string, path: string): Promise<void> {
  const res = await fetch(`${getApiBase()}/session/${encodeURIComponent(sessionName)}/send`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text: `${path} `, send_enter: false, paste: true }),
    signal: AbortSignal.timeout(SEND_TIMEOUT_MS),
  })
  if (!res.ok) throw new Error(`Send failed (${res.status})`)
}

export interface PictureNotice {
  text: string
  problem: boolean
}

/** Takes pictures for one session: uploads them side by side, pastes their paths in the
 * order they came. `notify` gets what to show now, null for nothing. */
export function createPictureSender(
  sessionName: string,
  notify: (notice: PictureNotice | null) => void
): (picture: File) => Promise<void> {
  let waiting = 0
  let last: Promise<void> = Promise.resolve()

  const deliver = async (upload: Promise<string>): Promise<string | null> => {
    let path: string
    try {
      path = await upload
    } catch (err) {
      console.error('Failed to upload picture:', err)
      return "The picture didn't upload"
    }
    try {
      await pastePath(sessionName, path)
      return null
    } catch (err) {
      console.error('Failed to paste picture path:', err)
      return "The picture is in Shared, but didn't reach the session"
    }
  }

  return (picture) => {
    const upload = uploadPicture(picture)
    // Handled in deliver, which may only get to it after the pictures before it
    upload.catch(() => {})
    waiting += 1
    notify(adding(waiting))
    last = last.then(async () => {
      const problem = await deliver(upload)
      waiting -= 1
      if (problem) notify({ text: problem, problem: true })
      else notify(waiting ? adding(waiting) : null)
    })
    return last
  }
}

const adding = (count: number): PictureNotice => ({
  text: count > 1 ? `Adding ${count} pictures…` : 'Adding picture…',
  problem: false,
})
