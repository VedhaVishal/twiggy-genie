import { useEffect, useRef, useState } from 'react'
import { api } from './api.js'

const CITIES = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune']
const DIETS = [
  ['veg', 'Vegetarian'],
  ['jain', 'Jain'],
  ['eggetarian', 'Eggetarian'],
  ['nonveg', 'Non-vegetarian'],
]

export default function Auth({ onToken }) {
  const [mode, setMode] = useState('login')
  const [f, setF] = useState({
    email: '', password: '', display_name: '', diet: 'veg', allergens: '',
    default_budget: '', city: 'Bengaluru', locality_id: '', address_line: '',
  })
  const [localities, setLocalities] = useState([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })
  const [clientId, setClientId] = useState(null)
  const [credential, setCredential] = useState('') // Google ID token, waiting for the profile
  const googleButton = useRef(null)
  const profile = mode === 'signup' || mode === 'google'

  useEffect(() => {
    api('/api/auth/config').then((c) => setClientId(c.google_client_id)).catch(() => {})
  }, [])

  useEffect(() => {
    if (!clientId || mode === 'google') return
    const draw = () => {
      if (!googleButton.current) return
      window.google.accounts.id.initialize({ client_id: clientId, callback: google })
      // A fixed width: without it the button grows when Google swaps in "Continue as …".
      const width = Math.min(400, googleButton.current.clientWidth || 320)
      window.google.accounts.id.renderButton(googleButton.current, { theme: 'outline', size: 'large', text: 'continue_with', width })
    }
    if (window.google?.accounts) return draw()
    const script = document.createElement('script')
    script.src = 'https://accounts.google.com/gsi/client'
    script.async = true
    script.onload = draw
    document.head.appendChild(script)
    return () => { script.onload = null }
  }, [clientId, mode]) // eslint-disable-line react-hooks/exhaustive-deps

  async function google({ credential: token }) {
    setError('')
    try {
      const res = await api('/api/auth/google', { method: 'POST', body: { credential: token } })
      if (!res.needs_profile) return onToken(res.token)
      setCredential(token)
      setF((cur) => ({ ...cur, email: res.email, display_name: res.name }))
      setMode('google')
    } catch (err) {
      setError(err.message)
    }
  }

  useEffect(() => {
    if (!profile) return
    let live = true
    api(`/api/localities?city=${encodeURIComponent(f.city)}`)
      .then((rows) => {
        if (!live) return
        setLocalities(rows)
        setF((cur) => ({ ...cur, locality_id: rows[0] ? String(rows[0].id) : '' }))
      })
      .catch(() => live && setLocalities([]))
    return () => { live = false }
  }, [profile, f.city])

  async function submit(e) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      const body =
        mode === 'login'
          ? { email: f.email, password: f.password }
          : {
              ...(mode === 'google' ? { credential } : { email: f.email, password: f.password }),
              display_name: f.display_name,
              diet: f.diet,
              allergens: f.allergens.split(',').map((s) => s.trim()).filter(Boolean),
              default_budget: f.default_budget ? Number(f.default_budget) : null,
              city: f.city,
              locality_id: Number(f.locality_id),
              address_line: f.address_line,
            }
      const res = await api(`/api/auth/${mode}`, { method: 'POST', body })
      onToken(res.token)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="auth">
      <h1>Twiggy Genie</h1>
      <p className="muted">Tell Genie what you feel like. It checks your diet and allergies, then orders after your yes.</p>
      <form onSubmit={submit} className="card">
        {mode === 'google' ? (
          <p>Signed in with Google as <strong>{f.email}</strong>. Tell us what you can eat before you order.</p>
        ) : (
          <>
          <div className="tabs" role="tablist">
            <button type="button" role="tab" aria-selected={mode === 'login'} onClick={() => setMode('login')}>Log in</button>
            <button type="button" role="tab" aria-selected={mode === 'signup'} onClick={() => setMode('signup')}>Sign up</button>
          </div>
          <label>Email<input type="email" required value={f.email} onChange={set('email')} autoComplete="email" /></label>
          <label>Password<input type="password" required minLength={8} value={f.password} onChange={set('password')} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} /></label>
          </>
        )}
        {profile && (
          <>
            <label>Name<input required value={f.display_name} onChange={set('display_name')} /></label>
            <label>Diet
              <select value={f.diet} onChange={set('diet')}>
                {DIETS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </label>
            <label>Allergies <span className="muted">(comma separated, e.g. peanut, dairy)</span>
              <input value={f.allergens} onChange={set('allergens')} />
            </label>
            <label>Usual budget in ₹ <span className="muted">(optional)</span>
              <input type="number" min="1" value={f.default_budget} onChange={set('default_budget')} />
            </label>
            <label>City
              <select value={f.city} onChange={set('city')}>
                {CITIES.map((c) => <option key={c}>{c}</option>)}
              </select>
            </label>
            <label>Area
              <select required value={f.locality_id} onChange={set('locality_id')}>
                {localities.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
              </select>
            </label>
            <label>Address<input required value={f.address_line} onChange={set('address_line')} /></label>
          </>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{busy ? 'Please wait…' : mode === 'login' ? 'Log in' : 'Create account'}</button>
        {clientId && mode !== 'google' && <div ref={googleButton} style={{ alignSelf: 'stretch', marginTop: 10, minHeight: 44 }} />}
      </form>
    </main>
  )
}
