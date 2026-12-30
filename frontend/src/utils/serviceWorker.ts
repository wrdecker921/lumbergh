const UPDATE_CHECK_MS = 30 * 60 * 1000

/** Look for a new service worker now and then while the page stays open. A new one takes
 * over quietly (`skipWaiting` in vite.config.ts) and the next load gets the new app.
 *
 * Don't go back to vite-plugin-pwa's `useRegisterSW` for this: it reloads every open page
 * by itself when a new worker takes over, whatever is half typed there. */
export function keepServiceWorkerFresh() {
  if (!navigator.serviceWorker) return
  const check = () => {
    try {
      navigator.serviceWorker
        .getRegistration()
        .then((registration) => registration?.update())
        .catch(() => {})
    } catch {
      // A restricted context: the next interval tries again.
    }
  }
  setInterval(check, UPDATE_CHECK_MS)
  // Also each time the tab comes back into view, so a ship is found before the next reload.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') check()
  })
}

/** Reload past the service worker and its caches, which would otherwise serve the old app
 * again. The next load registers a fresh worker. */
export async function hardReload() {
  // Both are missing on plain HTTP from another machine. Each step on its own: one that
  // fails must not keep the other from running, and an ordinary reload beats none.
  try {
    if (navigator.serviceWorker) {
      const registrations = await navigator.serviceWorker.getRegistrations()
      await Promise.allSettled(registrations.map((r) => r.unregister()))
    }
  } catch {
    // go on to the caches
  }
  try {
    if ('caches' in window) {
      const keys = await caches.keys()
      await Promise.allSettled(keys.map((k) => caches.delete(k)))
    }
  } catch {
    // go on to the reload
  }
  window.location.reload()
}
