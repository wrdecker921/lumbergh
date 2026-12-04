/** Files at or above this size (bytes, from the file tree's listing) are not fetched
 * or rendered until asked: the backend returns the whole body and the preview
 * highlights all of it, which is what freezes a tab on a log or a data dump. */
export const LARGE_FILE_BYTES = 1_000_000

export function isLargeFile(size: number | null | undefined): boolean {
  return typeof size === 'number' && size >= LARGE_FILE_BYTES
}

export function formatSize(bytes: number): string {
  if (bytes >= 1_000_000) return `${(bytes / 1_000_000).toFixed(1)} MB`
  if (bytes >= 1_000) return `${Math.round(bytes / 1_000)} KB`
  return `${bytes} B`
}

/** Above this many lines a loaded file skips syntax highlighting / markdown
 * rendering and is drawn as plain text, only the rows on screen (virtualized).
 * Highlighting a 4.6 MB log is what took the tab down. */
export const PLAIN_PREVIEW_LINES = 20_000

/** Whether loaded content is too big to highlight or render in full. */
export function needsPlainPreview(content: string): boolean {
  if (content.length >= LARGE_FILE_BYTES) return true
  return content.split('\n', PLAIN_PREVIEW_LINES + 2).length > PLAIN_PREVIEW_LINES
}

/** highlight.js's language auto-detection (used when a file's language is unknown:
 * .log, .txt, no extension) tries every grammar on the whole text. Measured in
 * node on this machine: 100 KB of log took 7.5 s, 300 KB 20 s, and 1 MB ran out of
 * memory -- the "Show anyway" crash. Known languages are cheap (1 MB of TypeScript:
 * 0.45 s), so only auto-detection is capped. */
export const AUTO_HIGHLIGHT_MAX_CHARS = 20_000

export function escapeHtml(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}
