import { useEffect, useState } from 'react'
import { hardReload } from '../utils/serviceWorker'

/** A small "new version, reload" hint for a tab still running an older app: shown when a new
 * service worker takes over this page (a ship landed; the worker takes over quietly and does
 * not reload anything), or when a piece of the app that is only loaded on use (a Mermaid
 * diagram type, say) is no longer there because it was renamed by the ship. It never reloads
 * by itself: whatever is half typed stays until Reload is pressed. Shown on every machine,
 * the one that ships too, where the "Lumbergh updated" notice is off. */
export default function NewVersionHint() {
  const [show, setShow] = useState(false)

  useEffect(() => {
    const sw = navigator.serviceWorker
    // The first install takes over a page that had no worker (a first visit, or a page just
    // hard-reloaded, which unregisters it): that is not a new version, but every takeover
    // after it is.
    let hadController = !!sw?.controller
    // A page loaded past a worker that another tab still keeps (a hard reload unregisters,
    // but the registration lives on while any tab uses it) is not controlled yet; the next
    // worker to take it over is a new version.
    sw?.getRegistration?.()
      .then((r) => {
        if (r?.active) hadController = true
      })
      .catch(() => {})
    const onTakeover = () => {
      if (hadController) setShow(true)
      hadController = true
    }
    const onMissingPiece = () => setShow(true)
    sw?.addEventListener('controllerchange', onTakeover)
    window.addEventListener('vite:preloadError', onMissingPiece)
    return () => {
      sw?.removeEventListener('controllerchange', onTakeover)
      window.removeEventListener('vite:preloadError', onMissingPiece)
    }
  }, [])

  if (!show) return null
  return (
    <div
      data-testid="new-version-hint"
      role="status"
      className="fixed bottom-4 left-1/2 -translate-x-1/2 z-50 max-w-xs bg-bg-surface border border-border-default rounded-[var(--radius-xl)] shadow-lg px-3 py-2 text-xs flex items-center gap-2"
    >
      <span className="text-text-secondary">A new version of Lumbergh is ready.</span>
      <button
        onClick={() => void hardReload()}
        className="px-2 py-0.5 bg-control-bg hover:bg-control-bg-hover rounded text-text-primary"
      >
        Reload
      </button>
      <button
        onClick={() => setShow(false)}
        className="px-1 text-text-tertiary hover:text-text-secondary"
        aria-label="Later"
      >
        Later
      </button>
    </div>
  )
}
