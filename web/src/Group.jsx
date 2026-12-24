import { useCallback, useEffect, useReducer, useRef, useState } from 'react'
import { api, ApiError, streamSSE } from './api.js'
import { photoFor } from './art.js'
import { GROUP, GROUP_CART } from './fixtures.js'
import {
  canPreview,
  groupError,
  groupReduce,
  initialGroup,
  memberRows,
  myQty,
  refusalMessage,
  shareUrl,
  statusLine,
} from './group.js'

const rupee = (n) => `₹${n}`

function Menu({ code, token, group, onChanged, onError }) {
  const [restaurants, setRestaurants] = useState([])
  const [pick, setPick] = useState(null)
  const [dishes, setDishes] = useState([])
  const [busy, setBusy] = useState(false)
  const [closed, setClosed] = useState('')
  const rid = group.restaurant_id || pick

  // An empty group has no restaurant yet: the first member to add a dish fixes it.
  useEffect(() => {
    if (group.restaurant_id) return
    api(`/api/groups/${code}/restaurants`, { token }).then((r) => {
      setRestaurants(r.restaurants || [])
      if (!r.restaurants?.length) setClosed(r.note || 'No restaurant can take orders right now.')
    }).catch(() => {})
  }, [group.restaurant_id, code, token])

  useEffect(() => {
    if (!rid) return
    api(`/api/restaurants/${rid}/menu`, { token }) // the server hides dishes unsafe for YOU
      .then((r) => setDishes(r.dishes || []))
      .catch((e) => onError(refusalMessage(e)))
  }, [rid, token]) // eslint-disable-line react-hooks/exhaustive-deps

  async function setQty(dish, qty) {
    setBusy(true)
    try {
      if (myQty(group, dish.id) === 0) {
        await api('/api/cart/items', { method: 'POST', token, body: { dish_id: dish.id, quantity: qty, group_code: code } })
      } else {
        await api(`/api/cart/items/${dish.id}`, { method: 'PATCH', token, body: { quantity: qty, group_code: code } })
      }
      await onChanged()
    } catch (e) {
      onError(refusalMessage(e))
    } finally {
      setBusy(false)
    }
  }

  if (!rid) {
    return (
      <section aria-label="Pick a restaurant">
        <h3>Pick a restaurant</h3>
        <p className="muted">The first dish added decides the restaurant for everyone.</p>
        {closed && <p className="warn">{closed}</p>}
        <div className="chips">
          {restaurants.map((r) => (
            <button key={r.id} className="chip" onClick={() => setPick(r.id)}>
              <strong>{r.name}</strong>
              <span className="muted">{r.cuisine} · ★ {r.rating} · {r.eta_minutes} min</span>
            </button>
          ))}
        </div>
      </section>
    )
  }
  return (
    <section aria-label="Menu">
      {!group.restaurant_id && <button className="link" onClick={() => { setPick(null); setDishes([]) }}>← Other restaurants</button>}
      <h3>{group.restaurant_name || 'Menu'}</h3>
      <ul className="menu">
        {dishes.filter((d) => d.safe_for_you !== false).map((d) => {
          const q = myQty(group, d.id)
          return (
            <li key={d.id}>
              <span className="thumb" aria-hidden="true">{photoFor(d.name) ? <img src={photoFor(d.name)} alt="" /> : '🍽️'}</span>
              <span className="dish">{d.name}<span className="muted">{rupee(d.price)} · spice {d.spice_level}</span></span>
              <span className="qty">
                {q > 0 && <button disabled={busy} onClick={() => setQty(d, q - 1)} aria-label={`One less ${d.name}`}>−</button>}
                {q > 0 && <strong>{q}</strong>}
                <button disabled={busy} onClick={() => setQty(d, q + 1)} aria-label={`Add ${d.name}`}>{q > 0 ? '+' : 'Add'}</button>
              </span>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

function OwnerPreview({ code, token, group, onError, onChanged }) {
  const [p, setP] = useState(null)
  const [ack, setAck] = useState(false)
  const [busy, setBusy] = useState(false)

  async function preview() {
    setBusy(true)
    try {
      setP(await api('/api/orders/preview', { method: 'POST', token, body: { group_code: code } }))
      setAck(false)
    } catch (e) {
      onError(refusalMessage(e))
    } finally {
      setBusy(false)
    }
  }
  async function confirm() {
    setBusy(true)
    try {
      await api('/api/orders', { method: 'POST', token, body: { confirmation_id: p.confirmation_id, high_value_ack: p.requires_high_value_ack && ack } })
      setP(null)
      await onChanged()
    } catch (e) {
      onError(refusalMessage(e)) // e.g. CART_CHANGED when someone added a dish after the preview
      setP(null)
    } finally {
      setBusy(false)
    }
  }

  if (!canPreview(group)) return null
  return (
    <section className="preview" aria-label="Group order preview">
      {!p ? (
        <button className="primary" disabled={busy} onClick={preview}>Preview group order</button>
      ) : (
        <>
          <h3>Group order</h3>
          <ul>{p.cart.lines.map((l) => <li key={l.dish_id}><span>{l.qty} × {l.name}</span><span>{rupee(l.line_total)}</span></li>)}</ul>
          <p className="total"><strong>Total {rupee(p.total)}</strong> · about {p.eta_minutes} min · to {p.deliver_to}</p>
          {p.requires_high_value_ack && (
            <label className="ack">
              <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
              I confirm the amount of {rupee(p.total)}
              {p.reasons?.includes('ABOVE_2000') ? ' (above ₹2,000)' : ''}
              {p.reasons?.includes('OVER_BUDGET') ? ' (over your budget)' : ''}
            </label>
          )}
          <div className="actions">
            <button className="primary" disabled={busy || (p.requires_high_value_ack && !ack)} onClick={confirm}>Confirm order</button>
            <button disabled={busy} onClick={() => setP(null)}>Cancel</button>
          </div>
        </>
      )}
    </section>
  )
}

// /g/<code>: menu, members' lines, share link, live view (SSE group_updated), and for the
// organiser Preview → Confirm. `?demo=1` renders contract fixtures with no server.
export default function Group({ code, token, onBack }) {
  const demo = new URLSearchParams(location.search).has('demo')
  const [s, dispatch] = useReducer(
    (st, a) => groupReduce(st, a.type, a.data),
    demo ? { ...initialGroup, group: GROUP, cart: GROUP_CART } : initialGroup,
  )
  const [copied, setCopied] = useState(false)
  const [notice, setNotice] = useState('')
  const stop = useRef(false)

  const refresh = useCallback(async () => {
    if (demo) return
    dispatch({ type: 'loaded', data: await api(`/api/groups/${code}`, { token }) })
  }, [code, token, demo])

  useEffect(() => {
    if (demo) return
    stop.current = false
    const ctrl = new AbortController()
    ;(async () => {
      try {
        await api('/api/groups/join', { method: 'POST', body: { code }, token }) // idempotent
        await refresh()
        // The stream closes after ~25 s by design; reopen until the group ends.
        while (!stop.current) {
          await streamSSE(`/api/groups/${code}/events`, {
            token,
            signal: ctrl.signal,
            onEvent: (e, d) => {
              dispatch({ type: e, data: d })
              if (e === 'group_closed') stop.current = true
            },
          })
        }
      } catch (err) {
        if (ctrl.signal.aborted) return
        dispatch({ type: 'error', data: err instanceof ApiError ? groupError(err.code, err.message) : 'Lost the connection.' })
      }
    })()
    return () => {
      stop.current = true
      ctrl.abort()
    }
  }, [code, token, demo, refresh])

  const g = s.group
  const link = shareUrl(location.origin, code)
  const open = g && g.status === 'OPEN' && !s.closed

  async function copy() {
    try {
      await navigator.clipboard.writeText(link)
      setCopied(true)
    } catch { /* clipboard blocked: the link is still on screen */ }
  }
  async function closeGroup() {
    try {
      await api(`/api/groups/${code}`, { method: 'DELETE', token })
    } catch (err) {
      setNotice(refusalMessage(err))
    }
  }
  async function removeOthers(l) {
    try {
      await api(`/api/cart/items/${l.dish_id}`, { method: 'PATCH', token, body: { quantity: 0, group_code: code, member_no: l.member_no } })
      await refresh()
    } catch (err) {
      setNotice(refusalMessage(err))
    }
  }

  return (
    <div className="group">
      <header>
        <div className="brand">
          <img src="/logo.png" alt="" width="40" height="40" />
          <h1>Group order</h1>
        </div>
        <button className="primary" onClick={onBack}>⌂ Home</button>
      </header>
      <main>
        {(s.error || notice) && <p className="note error" role="alert">{s.error || notice}</p>}
        {!g && !s.error && <p className="muted">Opening the group…</p>}
        {g && (
          <>
            <section className="panel">
            <p><strong>{statusLine(s.closed ? { status: s.closed.status } : g)}</strong>
              {g.restaurant_name ? ` · ${g.restaurant_name}` : ' · no restaurant yet'}
              {` · organised by ${g.owner_name}`}</p>
            <div className="share">
              <input readOnly value={link} aria-label="Share link" onFocus={(e) => e.target.select()} />
              <button onClick={copy}>{copied ? 'Copied' : 'Copy link'}</button>
            </div>
            </section>
            <ul className="members">
              {memberRows(g).map((m) => (
                <li key={m.member_no} className="panel">
                  <strong>{m.name}{m.is_owner ? ' (organiser)' : ''}</strong>
                  <span className="share-due">share {rupee(m.subtotal)}</span>
                  <ul>
                    {m.lines.map((l) => (
                      <li key={l.dish_id}>
                        {l.qty} × {l.name} <span className="muted">{rupee(l.line_total)}{l.mine ? ' · yours' : ''}</span>
                        {g.you_are_owner && !l.mine && open && (
                          <button className="link" onClick={() => removeOthers(l)} aria-label={`Remove ${l.name} from ${m.name}`}>remove</button>
                        )}
                      </li>
                    ))}
                    {m.lines.length === 0 && <li className="muted">nothing yet</li>}
                  </ul>
                </li>
              ))}
            </ul>
            {s.cart && <p className="total"><strong>Group total {rupee(s.cart.total)}</strong>{s.cart.eta_minutes ? ` · about ${s.cart.eta_minutes} min` : ''}</p>}
            {s.closed?.order_id && <p>Order placed: {s.closed.order_id}</p>}
            {open && !demo && <Menu code={code} token={token} group={g} onChanged={refresh} onError={setNotice} />}
            {!demo && <OwnerPreview code={code} token={token} group={s.closed ? { ...g, status: 'CLOSED' } : g} onError={setNotice} onChanged={refresh} />}
            {g.you_are_owner && open && <p><button onClick={closeGroup}>Close this group</button></p>}
            <p className="muted">Only the organiser can preview and confirm. Everyone’s dishes are checked against their own diet and allergies, and against the organiser’s.</p>
          </>
        )}
      </main>
    </div>
  )
}
