import { describe, it, expect } from 'vitest'
import { OUTSIDE, markCaller } from '../../viteCallerGuard'

const LOCAL = '192.168.1.5'

/** What the backend is told about a call; undefined when it is fine. */
function marked(remote: string, headers: Record<string, string> = {}, local = LOCAL) {
  const req = { headers: { host: 'localhost:5173', ...headers } as Record<string, string> }
  markCaller({ ...req, socket: { remoteAddress: remote, localAddress: local } })
  return req.headers[OUTSIDE]
}

describe('who is calling the dev page', () => {
  it.each([
    '127.0.0.1',
    '::1',
    '::ffff:127.0.0.1',
    '100.64.0.1',
    '100.127.9.9',
    '::ffff:100.101.1.1',
    'fd7a:115c:a1e0::1',
    LOCAL, // this machine, by its own address
  ])('lets in this machine and the tailnet: %s', (a) => {
    expect(marked(a)).toBeUndefined()
  })

  it.each([
    '192.168.1.9',
    '10.0.0.2',
    '::ffff:192.168.1.9',
    '100.63.0.1',
    '100.128.0.1',
    'fe80::1',
    '8.8.8.8',
    '',
  ])('marks anyone else: %s', (a) => {
    expect(marked(a)).toBe('address')
  })

  it('cannot be talked out of it by headers the caller sends', () => {
    const spoof = { 'x-forwarded-for': '127.0.0.1', 'x-real-ip': '127.0.0.1', [OUTSIDE]: '' }
    expect(marked('192.168.1.9', spoof)).toBe('address')
  })

  it.each([
    ['localhost:5173', 'http://localhost:5173'],
    ['billy-desktop:5173', 'http://billy-desktop:5173'],
    ['100.101.1.1:5173', 'http://100.101.1.1:5173'],
    ['box.tail1.ts.net', 'https://box.tail1.ts.net'],
  ])('lets the page itself call, as %s', (host, origin) => {
    expect(marked('127.0.0.1', { host, origin, 'sec-fetch-site': 'same-origin' })).toBeUndefined()
  })

  it.each([
    [{ origin: 'https://evil.example' }],
    [{ origin: 'null' }],
    [{ 'sec-fetch-site': 'cross-site' }],
    [{ origin: 'http://localhost:9999' }],
    // A website that points its own name at this machine.
    [{ host: 'evil.example:5173', origin: 'http://evil.example:5173' }],
    [{ host: '8.8.8.8:5173', origin: 'http://8.8.8.8:5173' }],
    [{ host: 'evil.example:5173' }], // reading, without an Origin
  ])('marks a call made by another page: %o', (headers) => {
    expect(marked('127.0.0.1', headers as Record<string, string>)).toBe('page')
  })
})
