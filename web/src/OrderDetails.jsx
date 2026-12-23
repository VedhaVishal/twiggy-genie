import { useEffect, useState } from 'react'
import { api } from './api.js'
import MapView from './MapView.jsx'

const words = (s) => s.replaceAll('_', ' ').toLowerCase()
const time = (iso) => new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })

/** One past or running order, shown under its row. Reloaded when the list's status changes. */
export default function OrderDetails({ token, orderId, status }) {
  const [order, setOrder] = useState(null)
  const [note, setNote] = useState('')

  useEffect(() => {
    let live = true
    api(`/api/orders/${orderId}`, { token })
      .then((o) => live && setOrder(o))
      .catch((e) => live && setNote(e.message || 'Could not load this order.'))
    return () => { live = false }
  }, [token, orderId, status])

  if (note) return <p className="warn">{note}</p>
  if (!order) return <p className="muted">Loading…</p>
  return (
    <div className="order-details">
      <div>
        <ul className="lines">
          {order.items.map((i) => (
            <li key={i.dish_id}><span>{i.qty} × {i.name}</span><span>₹{i.line_total}</span></li>
          ))}
          <li><strong>Total</strong><strong>₹{order.total}</strong></li>
        </ul>
        <ul className="lines timeline">
          {order.timeline.map((t) => (
            <li key={t.status}><span>{words(t.status)}</span><span>{time(t.at)}</span></li>
          ))}
        </ul>
        {order.eta_remaining_minutes > 0 && <p>About {order.eta_remaining_minutes} min to go</p>}
        <p className="muted order-id">{order.order_id}</p>
      </div>
      <MapView token={token} query={`order_id=${encodeURIComponent(order.order_id)}`} />
    </div>
  )
}
