import { getApiBase } from '../config'

/** The pictures in a paste; none when the paste is xterm's to handle.
 *
 * Text wins when both are there: a copied spreadsheet range or a dictation tool can bring
 * a picture along, and what was meant is the words. */
export function pastedPictures(data: DataTransfer | null): File[] {
  if (!data || data.getData('text/plain')) return []
  return [...data.items]
    .filter((item) => item.type.startsWith('image/'))
    .map((item) => item.getAsFile())
    .filter((file) => file !== null)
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
    const pictures = pastedPictures(data)
    if (!pictures.length) {
      if (data && !data.items.length) nothing?.()
      return
    }
    event.preventDefault()
    event.stopPropagation()
    for (const picture of pictures) take(picture)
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

/** The last delivery per session, so that order holds when its terminal is left and opened
 * again while pictures are still on their way. */
const lastDelivery = new Map<string, Promise<void>>()

/** Takes pictures for one session: uploads them side by side, pastes their paths in the
 * order they came. `onAdding` gets how many are on their way, `onProblem` each failure:
 * apart, so that a picture that gets through does not wipe the news of one that did not. */
export function createPictureSender(
  sessionName: string,
  onAdding: (count: number) => void,
  onProblem: (text: string) => void
): (picture: File) => Promise<void> {
  let waiting = 0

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
    onAdding((waiting += 1))
    const delivery = (lastDelivery.get(sessionName) ?? Promise.resolve()).then(async () => {
      const problem = await deliver(upload)
      onAdding((waiting -= 1))
      if (problem) onProblem(problem)
      if (lastDelivery.get(sessionName) === delivery) lastDelivery.delete(sessionName)
    })
    lastDelivery.set(sessionName, delivery)
    return delivery
  }
}
