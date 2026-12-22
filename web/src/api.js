// API helpers. Authenticated streams use fetch, not EventSource: EventSource can't send an
// Authorization header (contracts/sse_events.md, the browser must read SSE with fetch).

const store = {
  get(k) {
    try { return localStorage.getItem(k) } catch { return null }
  },
  set(k, v) {
    try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v) } catch { /* private mode */ }
  },
}
export { store }

export class ApiError extends Error {
  constructor(code, message, status, details = {}) {
    super(message)
    this.code = code
    this.status = status
    this.details = details
  }
}

async function toError(res) {
  let body = null
  try { body = await res.json() } catch { /* not JSON */ }
  const e = body && body.error
  return new ApiError(
    e?.code || 'ERROR',
    e?.message || `Request failed (${res.status})`,
    res.status,
    e?.details || {},
  )
}

export async function api(path, { method = 'GET', body, token } = {}) {
  const res = await fetch(path, {
    method,
    headers: {
      ...(body ? { 'Content-Type': 'application/json' } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) throw await toError(res)
  return res.json()
}

// Split an SSE byte stream into { event, data } frames. Exported for the tests of the parser.
export function parseFrames(buffer) {
  const frames = []
  let rest = buffer
  let i
  while ((i = rest.indexOf('\n\n')) !== -1) {
    const raw = rest.slice(0, i)
    rest = rest.slice(i + 2)
    let event = 'message'
    let data = ''
    for (const line of raw.split('\n')) {
      if (line.startsWith('event: ')) event = line.slice(7)
      else if (line.startsWith('data: ')) data += line.slice(6)
    }
    if (data) {
      try { frames.push({ event, data: JSON.parse(data) }) } catch { /* skip a broken frame */ }
    }
  }
  return { frames, rest }
}

export async function streamSSE(path, { method = 'GET', body, token, onEvent, signal }) {
  const res = await fetch(path, {
    method,
    headers: {
      ...(body ? { 'Content-Type': 'application/json' } : {}),
      Authorization: `Bearer ${token}`,
    },
    body: body ? JSON.stringify(body) : undefined,
    signal,
  })
  if (!res.ok) throw await toError(res)
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const { frames, rest } = parseFrames(buffer)
    buffer = rest
    for (const f of frames) onEvent(f.event, f.data)
  }
}
