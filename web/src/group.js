// Pure state for the group-order screen (contracts/http_api.md, sse_events.md, D43-D45).

export const initialGroup = { group: null, cart: null, closed: null, error: '' }

export function groupReduce(state, event, d) {
  switch (event) {
    case 'loaded':
    case 'group_updated':
      return { ...state, group: d.group, cart: d.cart ?? state.cart, error: '' }
    case 'group_closed':
      return { ...state, closed: { status: d.status, order_id: d.order_id } }
    case 'error':
      return { ...state, error: d }
    default:
      return state
  }
}

export function shareUrl(origin, code) {
  return `${origin.replace(/\/$/, '')}/g/${code}`
}

/** "/g/<code>" → code, else null. The code is URL-safe base64, so a strict match is enough. */
export function codeFromPath(pathname) {
  const m = /^\/g\/([A-Za-z0-9_-]{8,128})\/?$/.exec(pathname || '')
  return m ? m[1] : null
}

export const GROUP_ERRORS = {
  GROUP_NOT_FOUND: 'This group link isn’t valid. Ask the organiser for a new one.',
  GROUP_EXPIRED: 'This group order has expired (links last 2 hours).',
  GROUP_CLOSED: 'This group order is closed or already placed.',
  GROUP_FULL: 'This group is full (10 people).',
}

export function groupError(code, fallback) {
  return GROUP_ERRORS[code] || fallback || 'Could not open this group order.'
}

export function statusLine(g) {
  if (!g) return ''
  const names = { OPEN: 'Open', PLACED: 'Order placed', CLOSED: 'Closed by the organiser', EXPIRED: 'Expired' }
  return names[g.status] || g.status
}

/** Members with their dishes, for display. `mine` marks the viewer's own lines. */
export function memberRows(g) {
  if (!g) return []
  return (g.members || []).map((m) => ({
    ...m,
    lines: (g.lines || []).filter((l) => l.member_no === m.member_no),
  }))
}
