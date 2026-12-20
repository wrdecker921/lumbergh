export const enc = encodeURIComponent

/** Fetch JSON; a failure comes back as `{ detail }`, its reason in words. */
export async function getJson(url: string, body?: object): Promise<Record<string, unknown>> {
  try {
    const res = await fetch(url, {
      method: body === undefined ? 'GET' : 'POST',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) return { detail: typeof data.detail === 'string' ? data.detail : `${res.status}` }
    return data
  } catch {
    return { detail: 'could not reach Lumbergh (is the server running?)' }
  }
}
