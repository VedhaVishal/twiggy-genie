import test from 'node:test'
import assert from 'node:assert/strict'
import { initialState, reduce, fromHistory, progressLine } from './chatState.js'
import { parseFrames } from './api.js'

const ev = (s, event, data) => reduce(s, { type: 'event', event, data })

test('a turn streams text, traces tools and ends not busy', () => {
  let s = reduce(initialState, { type: 'send', text: 'something spicy' })
  assert.equal(s.busy, true)
  assert.deepEqual(s.messages.map((m) => m.role), ['user', 'assistant'])
  s = ev(s, 'turn_start', { conversation_id: 'c1', turn_id: 't' })
  s = ev(s, 'tool_call', { call_id: 'a', name: 'search_restaurants', input: {} })
  s = ev(s, 'tool_result', { call_id: 'a', name: 'search_restaurants', ok: true, summary: '3 restaurants' })
  s = ev(s, 'token', { text: 'Found ' })
  s = ev(s, 'token', { text: 'three.' })
  s = ev(s, 'done', {})
  const a = s.messages[1]
  assert.equal(s.conversationId, 'c1')
  assert.equal(a.text, 'Found three.')
  assert.deepEqual(a.trace.map((t) => [t.status, t.summary]), [['ok', '3 restaurants']])
  assert.equal(s.busy, false)
})

test('BRAIN_UNAVAILABLE becomes a friendly banner, not a red error', () => {
  let s = reduce(initialState, { type: 'send', text: 'x' })
  s = ev(s, 'error', { code: 'BRAIN_UNAVAILABLE', message: "Genie's local brain isn't available." })
  const note = s.messages.at(-1)
  assert.equal(s.busy, false)
  assert.equal(note.banner, true)
  assert.ok(!note.error)
  assert.match(note.text, /runs locally in this build; the REST API and MCP server are live/)
})

test('a failed tool shows as an error row with its code', () => {
  let s = reduce(initialState, { type: 'send', text: 'x' })
  s = ev(s, 'tool_call', { call_id: 'a', name: 'add_to_cart', input: {} })
  s = ev(s, 'tool_result', { call_id: 'a', ok: false, summary: 'ALLERGEN_VIOLATION: peanut', error_code: 'ALLERGEN_VIOLATION' })
  assert.equal(s.messages[1].trace[0].status, 'error')
  assert.equal(s.messages[1].trace[0].error_code, 'ALLERGEN_VIOLATION')
})

test('preview opens, a cart change voids it, a new preview replaces it', () => {
  let s = reduce(initialState, { type: 'send', text: 'order' })
  s = ev(s, 'confirmation_required', { confirmation_id: 'c1', total: 250 })
  assert.equal(s.messages[1].preview.status, 'open')
  s = ev(s, 'cart_updated', { cart: { total: 500 } })
  assert.equal(s.messages[1].preview.status, 'superseded')
  assert.equal(s.cart.total, 500)
  s = ev(s, 'confirmation_required', { confirmation_id: 'c2', total: 500 })
  assert.equal(s.messages[1].preview.confirmation_id, 'c2')
  assert.equal(s.messages[1].preview.status, 'open')
})

test('order_placed closes the preview, clears the cart, and starts tracking', () => {
  let s = reduce(initialState, { type: 'send', text: 'yes' })
  s = ev(s, 'cart_updated', { cart: { total: 250 } })
  s = ev(s, 'confirmation_required', { confirmation_id: 'c1', total: 250 })
  s = ev(s, 'order_placed', { order_id: 'o1', total: 250, eta_minutes: 25 })
  assert.equal(s.messages[1].preview.status, 'placed')
  assert.equal(s.cart, null)
  assert.equal(s.order.order_id, 'o1')
})

test('the Confirm click adds an assistant bubble but no user bubble', () => {
  const s = reduce(initialState, { type: 'send' })
  assert.deepEqual(s.messages.map((m) => m.role), ['assistant'])
})

test('error and guardrail events become notes; error ends the turn', () => {
  let s = reduce(initialState, { type: 'send', text: 'x' })
  s = ev(s, 'guardrail', { code: 'AWAITING_USER_CONFIRMATION', message: 'wait for yes' })
  s = ev(s, 'error', { code: 'MODEL_BUSY', message: 'Genie is busy' })
  assert.deepEqual(s.messages.filter((m) => m.role === 'note').map((m) => m.text), ['wait for yes', 'Genie is busy'])
  assert.equal(s.busy, false)
})

test('history rebuild keeps human and assistant text and skips tool rows', () => {
  const rows = [
    { role: 'user', content: [{ type: 'text', text: 'hi' }] },
    { role: 'assistant', content: [{ type: 'tool_use', id: 't', name: 'x', input: {} }] },
    { role: 'user', content: [{ type: 'tool_result', tool_use_id: 't', content: '{}' }] },
    { role: 'assistant', content: [{ type: 'text', text: 'Hello ₹250' }] },
  ]
  assert.deepEqual(fromHistory(rows).map((m) => [m.role, m.text]), [['user', 'hi'], ['assistant', 'Hello ₹250']])
})

test('SSE parser handles split chunks and keeps the unfinished tail', () => {
  const a = parseFrames('event: token\ndata: {"text":"a"}\n\nevent: tok')
  assert.deepEqual(a.frames, [{ event: 'token', data: { text: 'a' } }])
  assert.equal(a.rest, 'event: tok')
  const b = parseFrames(a.rest + 'en\ndata: {"text":"b"}\n\n')
  assert.deepEqual(b.frames, [{ event: 'token', data: { text: 'b' } }])
})

test('the progress line starts at once and follows the tools', () => {
  let s = reduce(initialState, { type: 'send', text: 'veg under 500' })
  const line = () => progressLine(s.messages.at(-1).trace)
  assert.equal(line(), 'On it…')
  s = ev(s, 'tool_call', { call_id: 'a', name: 'search_restaurants', input: { query: 'veg', max_price: 500 } })
  assert.equal(line(), 'Looking for veg under ₹500…')
  s = ev(s, 'tool_result', { call_id: 'a', ok: true })
  assert.equal(line(), 'Picking a dish…')
  s = ev(s, 'tool_call', { call_id: 'b', name: 'preview_order', input: {} })
  assert.equal(line(), 'Checking the total and delivery time…')
  s = ev(s, 'tool_call', { call_id: 'c', name: 'something_new' })
  assert.equal(line(), 'Working on it…')
  assert.equal(progressLine([{ name: 'search_restaurants', status: 'pending' }]), 'Looking for food…')
  assert.equal(progressLine([{ name: 'place_order', status: 'error' }]), 'Working on it…')
})
