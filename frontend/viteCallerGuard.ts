/** Who is calling the dev page. Vite passes /api on to the backend, which then sees every
 * caller as this machine; only Vite knows the real connection. So Vite says it: a call from
 * outside this machine and the Tailscale network, or sent by another website's page, gets a
 * header that the backend's gripe endpoints refuse (backend/lumbergh/caller.py). A caller can
 * add that header but never take it off. */
export const OUTSIDE = 'x-lumbergh-outside'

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

/** Not another website's page: no Origin (a script, a plain visit), or the page's own. The
 * name must also be one that only this machine or the tailnet answers to, so a website
 * cannot point its own name here. */
export function ownPage(headers: Headers, local: string | undefined): boolean {
  if (headers['sec-fetch-site'] === 'cross-site') return false
  const host = String(headers.host ?? '').toLowerCase()
  const name = host.replace(/:\d+$/, '').replace(/^\[|\]$/g, '')
  if (!name) return false
  if (/[.:]/.test(name) && !name.endsWith('.ts.net') && !nearby(name, local)) return false
  const origin = headers.origin
  if (origin === undefined) return true
  try {
    return new URL(String(origin)).host === host
  } catch {
    return false
  }
}

export function markCaller(req: {
  headers: Headers
  socket: { remoteAddress?: string; localAddress?: string }
}): void {
  const { remoteAddress, localAddress } = req.socket
  delete req.headers[OUTSIDE]
  if (!nearby(remoteAddress, localAddress)) req.headers[OUTSIDE] = 'address'
  else if (!ownPage(req.headers, localAddress)) req.headers[OUTSIDE] = 'page'
  // Checked here against the page's real address; the backend sees the proxy's instead.
  else delete req.headers.origin
}
