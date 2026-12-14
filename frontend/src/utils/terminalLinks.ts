/** Open a link the terminal was handed (an OSC 8 hyperlink: text with a URL
 * behind it) in a new tab. Only a left click: xterm activates a link on the
 * release of any button, and a right-click (context menu) or middle-click
 * (paste) over one must not open it. Only web links: a program in the pane
 * chooses the URL, so `file:`, `javascript:` and the rest are ignored. */
export function openTerminalLink(event: Pick<MouseEvent, 'button'>, uri: string): void {
  if (event.button !== 0) return
  let url: URL
  try {
    url = new URL(uri)
  } catch {
    return
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return
  window.open(uri, '_blank', 'noopener,noreferrer')
}
