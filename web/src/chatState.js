// Pure state for the chat screen: one reducer turns SSE events into what the UI shows.
// Kept free of React so `node --test web/src` can check it.

export const initialState = {
  conversationId: null,
  messages: [], // { id, role: 'user'|'assistant'|'note', text, trace: [], preview: null }
  cart: null,
  order: null, // { order_id, total, eta_minutes }
  restored: false, // reloaded from history and nothing typed since (voice must not auto-send)
  busy: false,
}

let seq = 0
const nid = () => `m${++seq}`

const assistant = () => ({ id: nid(), role: 'assistant', text: '', trace: [], preview: null })

function updateLast(state, fn) {
  const messages = state.messages.slice()
  let i = messages.length - 1
  while (i >= 0 && messages[i].role !== 'assistant') i--
  if (i < 0) return state
  messages[i] = fn(messages[i])
  return { ...state, messages }
}

function closePreviews(messages, status) {
  return messages.map((m) =>
    m.preview && m.preview.status === 'open' ? { ...m, preview: { ...m.preview, status } } : m,
  )
}

export function reduce(state, action) {
  switch (action.type) {
    case 'rate':
      return {
        ...state,
        messages: state.messages.map((m) =>
          m.messageId === action.messageId ? { ...m, rating: action.rating } : m,
        ),
      }
    case 'cart_loaded': // what the server already holds, shown before anything is typed
      return { ...state, cart: action.cart }
    case 'reset':
      return { ...initialState }
    case 'load':
      return { ...state, conversationId: action.conversationId, messages: action.messages, restored: true }
    case 'send': // a typed message, or the Confirm click (no text of its own)
      return {
        ...state,
        busy: true,
        restored: action.text ? false : state.restored,
        messages: [
          ...state.messages,
          ...(action.text ? [{ id: nid(), role: 'user', text: action.text }] : []),
          assistant(),
        ],
      }
    case 'event':
      return onEvent(state, action.event, action.data)
    case 'failed':
      return { ...state, busy: false, messages: [...state.messages, { id: nid(), role: 'note', text: action.message, error: true }] }
    default:
      return state
  }
}

function onEvent(state, event, d) {
  switch (event) {
    case 'turn_start':
      return { ...state, conversationId: d.conversation_id }
    case 'token':
      return updateLast(state, (m) => ({ ...m, text: m.text + d.text }))
    case 'tool_call':
      return updateLast(state, (m) => ({
        ...m,
        trace: [...m.trace, { call_id: d.call_id, name: d.name, input: d.input, status: 'pending' }],
      }))
    case 'tool_result':
      return updateLast(state, (m) => ({
        ...m,
        trace: m.trace.map((t) =>
          t.call_id === d.call_id
            ? { ...t, status: d.ok ? 'ok' : 'error', summary: d.summary, error_code: d.error_code }
            : t,
        ),
      }))
    case 'cart_updated': // any cart change voids an open preview (D7)
      return { ...state, cart: d.cart, messages: closePreviews(state.messages, 'superseded') }
    case 'confirmation_required': {
      const closed = closePreviews(state.messages, 'superseded')
      const next = { ...state, messages: closed }
      return updateLast(next, (m) => ({ ...m, preview: { ...d, status: 'open' } }))
    }
    case 'order_placed':
      return {
        ...state,
        order: { order_id: d.order_id, total: d.total, eta_minutes: d.eta_minutes },
        cart: null,
        messages: closePreviews(state.messages, 'placed'),
      }
    case 'guardrail':
      return { ...state, messages: [...state.messages, { id: nid(), role: 'note', text: d.message }] }
    case 'error':
      if (d.code === 'BRAIN_UNAVAILABLE') {
        // No local Claude Code on this host (D41): a friendly banner, not a red error.
        return {
          ...state,
          busy: false,
          messages: [
            ...state.messages,
            {
              id: nid(),
              role: 'note',
              banner: true,
              text: `${d.message} Genie runs locally in this build; the REST API and MCP server are live.`,
            },
          ],
        }
      }
      return {
        ...state,
        busy: false,
        messages: [...state.messages, { id: nid(), role: 'note', text: d.message, error: true }],
      }
    case 'done': {
      const next = { ...state, busy: false }
      return d.message_id ? updateLast(next, (m) => ({ ...m, messageId: d.message_id })) : next
    }
    default:
      return state
  }
}

// What to show while Genie has not said anything yet (D87), read from the last tool it called.
// The app writes these lines itself: no model call, so the first one shows on send.
export function progressLine(trace) {
  const last = trace.at(-1)
  if (!last) return 'On it…'
  if (last.status === 'error') return 'Working on it…' // don't claim a refused step worked
  const done = last.status !== 'pending'
  switch (last.name) {
    case 'search_restaurants': {
      if (done) return 'Picking a dish…'
      const { query, cuisine, max_price: cap } = last.input || {}
      const what = String(query || cuisine || 'food').slice(0, 40)
      return `Looking for ${what}${cap ? ` under ₹${cap}` : ''}…`
    }
    case 'get_menu':
    case 'suggest_for_now':
    case 'get_my_usual':
      return done ? 'Picking a dish…' : 'Checking the menu…'
    case 'add_to_cart':
    case 'update_cart_item':
      return done ? 'Checking the total…' : 'Updating your cart…'
    case 'preview_order':
      return done ? 'Writing your summary…' : 'Checking the total and delivery time…'
    case 'place_order':
      return 'Placing your order…'
    default:
      return 'Working on it…'
  }
}

// Rebuild the visible chat from GET /api/conversations/{id}: text only, tool rows skipped.
export function fromHistory(rows) {
  const out = []
  for (const r of rows) {
    const blocks = Array.isArray(r.content) ? r.content : []
    if (blocks.some((b) => b.type === 'tool_result')) continue
    const text = blocks.filter((b) => b.type === 'text').map((b) => b.text).join('')
    if (!text) continue
    out.push({ id: nid(), role: r.role, text, trace: [], preview: null, messageId: r.role === 'assistant' ? r.id : undefined })
  }
  return out
}
