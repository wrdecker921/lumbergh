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
 * look like a dead key: a screenshot that never reached this machine's clipboard.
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

/** Save a picture to the Shared folder; resolves to its full path on the server, which is
 * the machine the sessions run on. */
export async function uploadPicture(picture: File): Promise<string> {
  const body = new FormData()
  body.append('file', picture)
  const res = await fetch(`${getApiBase()}/shared/upload`, { method: 'POST', body })
  if (!res.ok) throw new Error(`Upload failed (${res.status})`)
  const { path } = (await res.json()) as { path: string }
  return path
}
