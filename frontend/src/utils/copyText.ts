import { formatSize } from './largeFile'

/** Put `text` on the clipboard. Uses the async Clipboard API where the page is a
 * secure context, else falls back to a hidden textarea + execCommand('copy'), which
 * still works over plain http on a LAN/tailnet. Resolves false if both refuse. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // Permission refused or unsupported: try the fallback.
  }
  try {
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(area)
    return ok
  } catch {
    return false
  }
}

/** Above either limit, copying asks first: a paste that size is rarely intended. */
export const COPY_CONFIRM_LINES = 20_000
export const COPY_CONFIRM_CHARS = 1_000_000

/** A confirmation prompt for a large copy, or null when it is small enough to just do. */
export function largeCopyWarning(text: string): string | null {
  const lines = text.split('\n').length
  if (lines <= COPY_CONFIRM_LINES && text.length <= COPY_CONFIRM_CHARS) return null
  return `Copy ${formatSize(text.length)} (${lines.toLocaleString()} lines)?`
}
