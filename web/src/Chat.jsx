import { useEffect, useReducer, useRef, useState } from 'react'
import { api, ApiError, store, streamSSE } from './api.js'
import { fromHistory, initialState, reduce } from './chatState.js'
import OrderCard from './OrderCard.jsx'

const rupee = (n) => `₹${n}`

function Trace({ rows }) {
  if (!rows.length) return null
  return (
    <ul className="trace" aria-label="What Genie did">
      {rows.map((t) => (
        <li key={t.call_id} className={t.status}>
          <span className="mark" aria-hidden="true">{t.status === 'pending' ? '…' : t.status === 'ok' ? '✓' : '✗'}</span>
          <code>{t.name}</code>
          <span className="muted">{t.summary || 'working'}</span>
        </li>
      ))}
    </ul>
  )
}

function Preview({ p, onConfirm, onChange, busy }) {
  const [ack, setAck] = useState(false)
  const open = p.status === 'open'
  const needsAck = p.requires_high_value_ack
  return (
    <section className={`preview ${open ? '' : 'closed'}`} aria-label="Order preview">
      <h3>Your order</h3>
      <ul>
        {(p.cart?.lines || []).map((l) => (
          <li key={l.dish_id}><span>{l.qty} × {l.name}</span><span>{rupee(l.line_total)}</span></li>
        ))}
      </ul>
      <p className="total"><strong>Total {rupee(p.total)}</strong> · arrives in about {p.eta_minutes} min</p>
      {needsAck && (
        <label className="ack">
          <input type="checkbox" checked={ack} disabled={!open} onChange={(e) => setAck(e.target.checked)} />
          I confirm the amount of {rupee(p.total)}
          {p.reasons?.includes('ABOVE_2000') ? ' (above ₹2,000)' : ''}
          {p.reasons?.includes('OVER_BUDGET') ? ' (over your budget)' : ''}
        </label>
      )}
      {open ? (
        <div className="actions">
          <button className="primary" disabled={busy || (needsAck && !ack)} onClick={() => onConfirm(p.confirmation_id, needsAck && ack)}>Confirm order</button>
          <button disabled={busy} onClick={onChange}>Change</button>
        </div>
      ) : (
        <p className="muted">{p.status === 'placed' ? 'Order placed.' : 'This preview is out of date.'}</p>
      )}
    </section>
  )
}

function CartPanel({ cart }) {
  return (
    <section className="panel" aria-label="Your cart">
      <h2>Cart</h2>
      {!cart || !cart.lines?.length ? (
        <p className="muted">Empty. Ask Genie for something.</p>
      ) : (
        <>
          <p className="muted">{cart.restaurant_name}</p>
          <ul className="lines">
            {cart.lines.map((l) => (
              <li key={l.dish_id}><span>{l.qty} × {l.name}</span><span>{rupee(l.line_total)}</span></li>
            ))}
          </ul>
          <p className="total"><strong>{rupee(cart.total)}</strong>{cart.eta_minutes ? ` · ${cart.eta_minutes} min` : ''}</p>
          {cart.over_budget && <p className="warn">Over your budget</p>}
          {cart.above_2000 && <p className="warn">Above ₹2,000</p>}
        </>
      )}
    </section>
  )
}

export default function Chat({ token, onSignOut }) {
  const [state, dispatch] = useReducer(reduce, initialState)
  const [input, setInput] = useState('')
  const bottom = useRef(null)
  const inputRef = useRef(null)

  // Restore the last conversation after a reload (text only).
  useEffect(() => {
    const id = store.get('genie_conversation')
    if (!id) return
    api(`/api/conversations/${id}`, { token })
      .then((r) => dispatch({ type: 'load', conversationId: id, messages: fromHistory(r.messages) }))
      .catch(() => store.set('genie_conversation', null))
  }, [token])

  useEffect(() => {
    if (state.conversationId) store.set('genie_conversation', state.conversationId)
  }, [state.conversationId])

  useEffect(() => {
    bottom.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' })
  }, [state.messages, state.busy])

  async function run(path, body, text) {
    dispatch({ type: 'send', text })
    try {
      await streamSSE(path, {
        method: 'POST',
        body,
        token,
        onEvent: (event, data) => dispatch({ type: 'event', event, data }),
      })
      dispatch({ type: 'event', event: 'done', data: {} }) // a dropped stream must not leave us busy
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onSignOut()
      dispatch({ type: 'failed', message: err.message || 'Could not reach Genie.' })
    }
  }

  function send(e) {
    e.preventDefault()
    const text = input.trim()
    if (!text || state.busy) return
    setInput('')
    run('/api/chat', { conversation_id: state.conversationId, message: text }, text)
  }

  function confirm(confirmationId, ack) {
    run('/api/chat/confirm', {
      conversation_id: state.conversationId,
      confirmation_id: confirmationId,
      high_value_ack: ack,
    })
  }

  function change() {
    setInput('Change: ')
    inputRef.current?.focus()
  }

  function newChat() {
    store.set('genie_conversation', null)
    dispatch({ type: 'reset' })
  }

  return (
    <div className="shell">
      <header>
        <h1>Twiggy Genie</h1>
        <div>
          <button onClick={newChat} disabled={state.busy}>New chat</button>
          <button onClick={onSignOut}>Log out</button>
        </div>
      </header>
      <main className="chat">
        <div className="log" aria-live="polite">
          {state.messages.length === 0 && (
            <p className="muted hint">Try: “Order something spicy under ₹300 that arrives in 30 minutes. No peanuts.”</p>
          )}
          {state.messages.map((m) =>
            m.role === 'note' ? (
              <p key={m.id} className={`note ${m.error ? 'error' : ''} ${m.banner ? 'banner' : ''}`}>{m.text}</p>
            ) : (
              <div key={m.id} className={`msg ${m.role}`}>
                {m.role === 'assistant' && <Trace rows={m.trace} />}
                {m.text && <p>{m.text}</p>}
                {m.preview && <Preview p={m.preview} busy={state.busy} onConfirm={confirm} onChange={change} />}
                {m.role === 'assistant' && state.busy && !m.text && !m.trace.length && !m.preview && <p className="muted">Thinking…</p>}
              </div>
            ),
          )}
          <div ref={bottom} />
        </div>
        <form onSubmit={send} className="composer">
          <input
            ref={inputRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="What would you like to eat?"
            aria-label="Message to Genie"
            disabled={state.busy}
          />
          <button className="primary" disabled={state.busy || !input.trim()}>Send</button>
        </form>
      </main>
      <aside>
        <CartPanel cart={state.cart} />
        {state.order && <OrderCard key={state.order.order_id} order={state.order} token={token} />}
      </aside>
    </div>
  )
}
