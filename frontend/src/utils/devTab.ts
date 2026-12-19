/** Mark the Vite dev server's page so it can't be mistaken for prod's: "DEV " in
 * front of the title (kept there whenever anything changes the title), an
 * orange-tinted favicon, and a `dev-ui` class on <html> that gives the page its own
 * background greys (see index.css). Only called under import.meta.env.DEV; production
 * builds never include it, so prod's title, icon and colours stay exactly as they are. */
export const DEV_PREFIX = 'DEV '

export function withDevPrefix(title: string): string {
  return title.startsWith(DEV_PREFIX) ? title : `${DEV_PREFIX}${title}`
}

export function markDevTab(doc: Document = document): void {
  doc.documentElement.classList.add('dev-ui')
  const apply = () => {
    const next = withDevPrefix(doc.title)
    if (doc.title !== next) doc.title = next
  }
  apply()
  const titleEl = doc.querySelector('title')
  if (titleEl)
    new MutationObserver(apply).observe(titleEl, {
      childList: true,
      characterData: true,
      subtree: true,
    })
  tintFavicon(doc)
}

function tintFavicon(doc: Document): void {
  const link = doc.querySelector<HTMLLinkElement>('link[rel="icon"]')
  if (!link) return
  const img = new Image()
  img.onload = () => {
    try {
      const size = 64
      const canvas = doc.createElement('canvas')
      canvas.width = canvas.height = size
      const ctx = canvas.getContext('2d')
      if (!ctx) return
      ctx.drawImage(img, 0, 0, size, size)
      ctx.globalCompositeOperation = 'source-atop'
      ctx.fillStyle = 'rgba(255, 140, 0, 0.55)'
      ctx.fillRect(0, 0, size, size)
      link.href = canvas.toDataURL('image/png')
    } catch {
      // A tint is a nicety; the title prefix already tells the tabs apart.
    }
  }
  img.src = link.href
}
