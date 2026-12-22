import { useEffect, useReducer, useRef, useState } from 'react'
import { api, ApiError, streamSSE } from './api.js'
import { GROUP, GROUP_CART } from './fixtures.js'
import { groupError, groupReduce, initialGroup, memberRows, shareUrl, statusLine } from './group.js'

const rupee = (n) => `₹${n}`

// /g/<code>: members' lines, the share link and a live view (SSE group_updated).
// `?demo=1` renders contract fixtures with no server (while core's group services ship).
export default function Group({ code, token, onBack }) {
  const demo = new URLSearchParams(location.search).has('demo')
  const [s, dispatch] = useReducer(
    (st, a) => groupReduce(st, a.type, a.data),
    demo ? { ...initialGroup, group: GROUP, cart: GROUP_CART } : initialGroup,
  )
  const [copied, setCopied] = useState(false)
  const stop = useRef(false)

  useEffect(() => {
    if (demo) return
    stop.current = false
    const ctrl = new AbortController()
    ;(async () => {
      try {
        await api('/api/groups/join', { method: 'POST', body: { code }, token }) // idempotent
        const first = await api(`/api/groups/${code}`, { token })
        dispatchEvent_('loaded', first)
        // The stream closes after ~25 s by design; reopen until the group ends.
        while (!stop.current) {
          await streamSSE(`/api/groups/${code}/events`, {
            token,
            signal: ctrl.signal,
            onEvent: (e, d) => {
              dispatchEvent_(e, d)
              if (e === 'group_closed') stop.current = true
            },
          })
        }
      } catch (err) {
        if (ctrl.signal.aborted) return
        dispatchEvent_('error', err instanceof ApiError ? groupError(err.code, err.message) : 'Lost the connection.')
      }
    })()
    function dispatchEvent_(event, data) {
      dispatch({ type: event, data })
    }
    return () => {
      stop.current = true
      ctrl.abort()
    }
  }, [code, token, demo])

  const g = s.group
  const link = shareUrl(location.origin, code)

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
      dispatch({ type: 'error', data: groupError(err.code, err.message) })
    }
  }

  return (
    <div className="shell group">
      <header>
        <h1>Group order</h1>
        <button onClick={onBack}>Back to Genie</button>
      </header>
      <main className="chat">
        {s.error && <p className="note error">{s.error}</p>}
        {!g && !s.error && <p className="muted">Opening the group…</p>}
        {g && (
          <>
            <p><strong>{statusLine(s.closed ? { status: s.closed.status } : g)}</strong>
              {g.restaurant_name ? ` · ${g.restaurant_name}` : ' · no restaurant yet'}
              {` · organised by ${g.owner_name}`}</p>
            <div className="share">
              <input readOnly value={link} aria-label="Share link" onFocus={(e) => e.target.select()} />
              <button onClick={copy}>{copied ? 'Copied' : 'Copy link'}</button>
            </div>
            <ul className="members">
              {memberRows(g).map((m) => (
                <li key={m.member_no}>
                  <strong>{m.name}{m.is_owner ? ' (organiser)' : ''}</strong>
                  <span className="muted"> · {rupee(m.subtotal)}</span>
                  <ul>
                    {m.lines.map((l) => (
                      <li key={l.dish_id}>{l.qty} × {l.name} <span className="muted">{rupee(l.line_total)}{l.mine ? ' · yours' : ''}</span></li>
                    ))}
                    {m.lines.length === 0 && <li className="muted">nothing yet</li>}
                  </ul>
                </li>
              ))}
            </ul>
            {s.cart && <p className="total"><strong>Group total {rupee(s.cart.total)}</strong>{s.cart.eta_minutes ? ` · about ${s.cart.eta_minutes} min` : ''}</p>}
            {s.closed?.order_id && <p>Order placed: {s.closed.order_id}</p>}
            {g.you_are_owner && g.status === 'OPEN' && !s.closed && <button onClick={closeGroup}>Close this group</button>}
            <p className="muted">The organiser reviews the combined order and confirms it. Everyone’s dishes are checked against their own diet and allergies.</p>
          </>
        )}
      </main>
    </div>
  )
}
