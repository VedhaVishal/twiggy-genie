import { useEffect, useState } from 'react'
import { api, streamSSE } from './api.js'

const STEPS = ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED']
const LABEL = {
  PLACED: 'Placed',
  ACCEPTED: 'Accepted',
  PREPARING: 'Preparing',
  OUT_FOR_DELIVERY: 'On the way',
  DELIVERED: 'Delivered',
  CANCELLED: 'Cancelled',
}
const DONE = new Set(['DELIVERED', 'CANCELLED'])

// Live tracking (G3). The server closes the stream after ~25 s (D25), so reopen until terminal.
export default function OrderCard({ order, token }) {
  const [status, setStatus] = useState('PLACED')
  const [eta, setEta] = useState(order.eta_minutes)
  const [error, setError] = useState('')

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
    <section className="panel" aria-label="Order tracking">
      <h2>Order {order.order_id}</h2>
      <p className="muted">₹{order.total}</p>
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
    </section>
  )
}
