import { useEffect, useState } from 'react'
import { api } from './api.js'

// /connect?request=… : an outside AI app asks to use this account (D85). The user is already
// signed in here; Allow or Deny sends the browser back to the app.
export default function Connect({ token, onSignOut }) {
  const request = new URLSearchParams(location.search).get('request') || ''
  const [app, setApp] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api(`/api/oauth/request?request=${encodeURIComponent(request)}`, { token })
      .then(setApp)
      .catch((e) => (e.status === 401 ? onSignOut() : setError(e.message)))
  }, [request, token, onSignOut])

  async function answer(approve) {
    setBusy(true)
    try {
      const r = await api('/api/oauth/decision', { method: 'POST', token, body: { request, approve } })
      location.assign(r.redirect_to)
    } catch (e) {
      setError(e.message)
      setBusy(false)
    }
  }

  return (
    <div className="auth">
      <section className="panel" aria-label="Connect an app">
        <h1>Connect to Twiggy</h1>
        {error && <p className="warn" role="alert">{error}</p>}
        {!app && !error && <p className="muted">Checking the request…</p>}
        {app && !error && (
          <>
            <p>Signed in as <strong>{app.account_name}</strong> ({app.account_email})</p>
            <p><strong>{app.app_name}</strong> wants to use your account. It will return to <strong>{app.redirect_host}</strong>.</p>
            <p>It will be able to:</p>
            <ul>
              <li>use your diet, allergies and delivery address</li>
              <li>build your cart, place orders and cancel them</li>
              <li>see your orders</li>
            </ul>
            <p className="muted">Allow only if you just started this from your assistant.</p>
            <button className="primary" disabled={busy} onClick={() => answer(true)}>Allow</button>{' '}
            <button disabled={busy} onClick={() => answer(false)}>Deny</button>
          </>
        )}
        <p><button className="link" onClick={onSignOut}>Use a different account</button></p>
      </section>
    </div>
  )
}
