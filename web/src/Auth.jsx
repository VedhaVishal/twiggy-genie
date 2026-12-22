import { useEffect, useState } from 'react'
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

  useEffect(() => {
    if (mode !== 'signup') return
    let live = true
    api(`/api/localities?city=${encodeURIComponent(f.city)}`)
      .then((rows) => {
        if (!live) return
        setLocalities(rows)
        setF((cur) => ({ ...cur, locality_id: rows[0] ? String(rows[0].id) : '' }))
      })
      .catch(() => live && setLocalities([]))
    return () => { live = false }
  }, [mode, f.city])

  async function submit(e) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      const body =
        mode === 'login'
          ? { email: f.email, password: f.password }
          : {
              email: f.email,
              password: f.password,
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
        <div className="tabs" role="tablist">
          <button type="button" role="tab" aria-selected={mode === 'login'} onClick={() => setMode('login')}>Log in</button>
          <button type="button" role="tab" aria-selected={mode === 'signup'} onClick={() => setMode('signup')}>Sign up</button>
        </div>
        <label>Email<input type="email" required value={f.email} onChange={set('email')} autoComplete="email" /></label>
        <label>Password<input type="password" required minLength={8} value={f.password} onChange={set('password')} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} /></label>
        {mode === 'signup' && (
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
      </form>
    </main>
  )
}
