import { useEffect, useState } from 'react'
import { api, streamSSE } from './api.js'
import MapView from './MapView.jsx'

const STEPS = ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED']
const LABEL = {
  PLACED: 'Placed',
  ACCEPTED: 'Accepted',
  PREPARING: 'Preparing',
  OUT_FOR_DELIVERY: 'On the way',
  DELIVERED: 'Delivered',
  CANCELLED: 'Cancelled',
}
export const orderedAt = (iso) =>
  new Date(iso).toLocaleString([], { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })

const DONE = new Set(['DELIVERED', 'CANCELLED'])

// Live tracking (G3). The server closes the stream after ~25 s (D25), so reopen until terminal.
export default function OrderCard({ order, token }) {
  const [status, setStatus] = useState('PLACED')
  const [eta, setEta] = useState(order.eta_minutes)
  const [error, setError] = useState('')
  const [placedAt, setPlacedAt] = useState(null)

  useEffect(() => {
    api(`/api/orders/${order.order_id}`, { token })
      .then((o) => setPlacedAt(o.timeline?.[0]?.at))
      .catch(() => {}) // the card works without it
  }, [order.order_id, token])

  useEffect(() => {
    const ctrl = new AbortController()
    let live = true
    ;(async () => {
      while (live) {
        let terminal = false
        try {
          await streamSSE(`/api/orders/${order.order_id}/events`, {
            token,
            signal: ctrl.signal,
            onEvent: (event, d) => {
              if (event !== 'order_status') return
              setStatus(d.status)
              setEta(d.eta_remaining_minutes)
              terminal = DONE.has(d.status)
            },
          })
        } catch (e) {
          if (!live) return
        }
        if (terminal) return
        await new Promise((r) => setTimeout(r, 1000))
      }
    })()
    return () => {
      live = false
      ctrl.abort()
    }
  }, [order.order_id, token])

  async function cancel() {
    setError('')
    try {
      await api(`/api/orders/${order.order_id}/cancel`, { method: 'POST', token })
      setStatus('CANCELLED')
    } catch (e) {
      setError(e.message)
    }
  }

  const idx = STEPS.indexOf(status)
  const cancellable = status === 'PLACED' || status === 'ACCEPTED'
  return (
    <section className="panel hot" aria-label="Order tracking">
      <h2>🛵 Your order · ₹{order.total}</h2>
      <p className="muted order-id">{placedAt && `Ordered ${orderedAt(placedAt)} · `}{order.order_id}</p>
      <div className="split">
        <div>
      {status === 'CANCELLED' ? (
        <p className="warn">Cancelled</p>
      ) : (
        <ol className="steps">
          {STEPS.map((s, i) => (
            <li key={s} className={i < idx ? 'done' : i === idx ? 'now' : ''} aria-current={i === idx ? 'step' : undefined}>
              {LABEL[s]}
            </li>
          ))}
        </ol>
      )}
      {!DONE.has(status) && <p>About {eta} min to go</p>}
      {cancellable && <button onClick={cancel}>Cancel order</button>}
      {error && <p className="error" role="alert">{error}</p>}
        </div>
        <MapView token={token} query={`order_id=${encodeURIComponent(order.order_id)}`} />
      </div>
    </section>
  )
}
