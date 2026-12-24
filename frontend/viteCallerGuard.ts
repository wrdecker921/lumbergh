/** Who is calling the dev page. Vite passes /api on to the backend, which then sees every
 * caller as this machine; only Vite knows the real connection. So Vite says it: a call from
 * outside this machine and the Tailscale network, or sent by another website's page, gets a
 * header that the backend refuses (backend/lumbergh/caller.py: gripes both, the rest "page"). A caller can
 * add that header but never take it off. */
export const OUTSIDE = 'x-lumbergh-outside'
/** On every call Vite relays: the backend's Claude telemetry endpoint takes none of them. */
export const VIA = 'x-lumbergh-via'

type Headers = Record<string, string | string[] | undefined>

function plain(address: string | undefined): string {
  return (address ?? '').toLowerCase().replace(/^::ffff:(?=\d+\.)/, '')
}

/** Loopback, Tailscale's own ranges, or this machine calling its own address. */
export function nearby(remote: string | undefined, local: string | undefined): boolean {
  const a = plain(remote)
  if (!a) return false
  if (a === '::1' || /^127\.\d+\.\d+\.\d+$/.test(a) || a === plain(local)) return true
  const m = /^100\.(\d+)\.\d+\.\d+$/.exec(a)
  return m ? Number(m[1]) >= 64 && Number(m[1]) <= 127 : a.startsWith('fd7a:115c:a1e0:')
}

/** Not another website's page: the page's own origin, or none (a script, a plain visit). The
 * name must also be one that no website can have pointed here. The same rule as own_page in
 * backend/lumbergh/caller.py. */
export function ownPage(headers: Headers): boolean {
  const site = headers['sec-fetch-site']
  if (site !== undefined && site !== 'same-origin' && site !== 'none') return false
  // With a certificate Vite speaks HTTP/2, where the address has another name.
  const host = String(headers.host ?? headers[':authority'] ?? '').toLowerCase()
  const name = host.replace(/:\d+$/, '').replace(/^\[|\]$/g, '')
  if (!name) return false
  const address = /^\d+\.\d+\.\d+\.\d+$/.test(name) || name.includes(':')
  if (!address && name.includes('.') && !/\.(ts\.net|local|localhost)\.?$/.test(name)) return false
  const origin = headers.origin
  if (origin === undefined) return true
  try {
    return (
      new URL(String(origin)).host === new URL(`${String(origin).split(':')[0]}://${host}`).host
    )
  } catch {
    return false
  }
}

interface Caller {
  headers: Headers
  socket: { remoteAddress?: string; localAddress?: string }
}

export function markCaller(req: Caller): void {
  const { remoteAddress, localAddress } = req.socket
  delete req.headers[OUTSIDE]
  req.headers[VIA] = 'vite'
  if (!ownPage(req.headers)) {
    req.headers[OUTSIDE] = 'page'
    return
  }
  // Checked here against the page's real address; the backend sees the proxy's instead.
  delete req.headers.origin
  if (!nearby(remoteAddress, localAddress)) req.headers[OUTSIDE] = 'address'
}

/** The same for a websocket (the terminal): Vite's middleware never sees those, so it is said
 * on the request the proxy sends on. */
export function markSocket(
  onward: {
    setHeader: (name: string, value: string) => void
    removeHeader: (name: string) => void
  },
  req: Caller
): void {
  const seen: Caller = { headers: { ...req.headers }, socket: req.socket }
  markCaller(seen)
  for (const name of [OUTSIDE, 'origin']) {
    const value = seen.headers[name]
    if (value === undefined) onward.removeHeader(name)
    else onward.setHeader(name, String(value))
  }
}
