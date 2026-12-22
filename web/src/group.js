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

/** The viewer's own quantity of a dish (their line, not the merged cart). */
export function myQty(g, dishId) {
  const l = (g?.lines || []).find((x) => x.mine && x.dish_id === dishId)
  return l ? l.qty : 0
}

/** Only the organiser previews and confirms, and only while the group is open and has lines. */
export function canPreview(g, closed) {
  return Boolean(g && g.you_are_owner && g.status === 'OPEN' && !closed && (g.lines || []).length > 0)
}

/** A server refusal in words. A diet/allergen refusal says whose profile it was (D45). */
export function refusalMessage(err) {
  const who = err?.details?.profile
  const base = groupError(err?.code, err?.message)
  if (who === 'owner') return `${base} (This dish doesn’t suit the organiser’s profile, which applies to the whole group.)`
  if (who === 'yours') return `${base} (This dish doesn’t suit your profile.)`
  return base
}

/** Members with their dishes, for display. `mine` marks the viewer's own lines. */
export function memberRows(g) {
  if (!g) return []
  return (g.members || []).map((m) => ({
    ...m,
    lines: (g.lines || []).filter((l) => l.member_no === m.member_no),
  }))
}
