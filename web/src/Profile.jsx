import { useEffect, useState } from 'react'
import { api } from './api.js'

const CITIES = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune']
const DIETS = [['veg', 'Vegetarian'], ['jain', 'Jain'], ['eggetarian', 'Eggetarian'], ['nonveg', 'Non-vegetarian']]

const toForm = (me) => ({
  display_name: me.display_name || '',
  diet: me.diet,
  // PUT replaces both lists, so both must be in the box or an allergy would be lost
  allergens: [...(me.allergens || []), ...(me.unverifiable_allergens || [])].join(', '),
  default_budget: me.default_budget || '',
  city: me.city,
  locality_id: String(me.locality_id),
  address_line: me.address_line || '',
})

export default function Profile({ token, onSaved }) {
  const [me, setMe] = useState(null)
  const [f, setF] = useState(null)
  const [areas, setAreas] = useState([])
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api('/api/me', { token })
      .then((u) => { setMe(u); setF(toForm(u)) })
      .catch((e) => setNote(e.message))
  }, [token])

  useEffect(() => {
    if (!f?.city) return
    let live = true
    api(`/api/localities?city=${encodeURIComponent(f.city)}`)
      .then((rows) => {
        if (!live) return
        setAreas(rows)
        setF((cur) => (rows.some((r) => String(r.id) === cur.locality_id)
          ? cur
          : { ...cur, locality_id: rows[0] ? String(rows[0].id) : '' }))
      })
      .catch(() => live && setAreas([]))
    return () => { live = false }
  }, [f?.city])

  if (!f) return note ? <p className="warn">{note}</p> : null

  const set = (k) => (e) => {
    setNote('')
    const value = e.target.value
    // a new city needs a new street address: the old one isn't there
    setF((cur) => ({ ...cur, [k]: value, ...(k === 'city' ? { address_line: value === me.city ? me.address_line || '' : '' } : {}) }))
  }

  async function save(e) {
    e.preventDefault()
    setBusy(true)
    setNote('')
    try {
      const u = await api('/api/me', {
        method: 'PUT',
        token,
        body: {
          display_name: f.display_name || me.display_name,
          diet: f.diet,
          allergens: f.allergens.split(',').map((s) => s.trim()).filter(Boolean),
          default_budget: f.default_budget ? Number(f.default_budget) : null,
          city: f.city,
          locality_id: Number(f.locality_id),
          address_line: f.address_line,
        },
      })
      setMe(u)
      setF(toForm(u))
      setNote('Saved.')
      onSaved?.()
    } catch (err) {
      setNote(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="panel profile" onSubmit={save} aria-label="Profile">
      <h2>Profile</h2>
      <div className="grid">
        <label>Name<input value={f.display_name} onChange={set('display_name')} /></label>
        <label>Diet
          <select value={f.diet} onChange={set('diet')}>
            {DIETS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
        <label>Allergies <span className="muted">(comma separated)</span><input value={f.allergens} onChange={set('allergens')} /></label>
        <label>Budget ₹<input type="number" min="1" value={f.default_budget} onChange={set('default_budget')} /></label>
        <label>City
          <select value={f.city} onChange={set('city')}>
            {CITIES.map((c) => <option key={c}>{c}</option>)}
          </select>
        </label>
        <label>Area
          <select required value={f.locality_id} onChange={set('locality_id')}>
            {areas.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        </label>
      </div>
      <label>Address<input required value={f.address_line} onChange={set('address_line')} /></label>
      <button className="primary" disabled={busy}>{busy ? 'Saving…' : 'Save'}</button>
      {note && <span className="muted" role="status"> {note}</span>}
    </form>
  )
}
