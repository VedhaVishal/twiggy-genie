import { useEffect, useState } from 'react'
import { api } from './api.js'

const CUISINE_ICON = {
  'South Indian': '🥞', 'North Indian': '🍛', Biryani: '🍚', Chinese: '🥡', 'Street Food': '🌮',
  Desserts: '🍨', Healthy: '🥗', Seafood: '🦐',
}

// A compact list of restaurants near you; a row opens its menu. Picking a dish only fills the
// message box. The server has already removed dishes that don't suit your profile.
export default function Browse({ token, onPick }) {
  const [rows, setRows] = useState(null)
  const [filter, setFilter] = useState('')
  const [open, setOpen] = useState(null)
  const [menu, setMenu] = useState(null)
  const [note, setNote] = useState('')

  useEffect(() => {
    api('/api/restaurants?limit=20', { token })
      .then((r) => {
        setRows(r.restaurants)
        if (!r.restaurants.length && r.note) setNote(r.note)
      })
      .catch((e) => setNote(e.message))
  }, [token])

  function toggle(id) {
    setMenu(null)
    setNote('')
    if (open === id) return setOpen(null)
    setOpen(id)
    api(`/api/restaurants/${id}/menu`, { token }).then(setMenu).catch((e) => setNote(e.message))
  }

  const q = filter.trim().toLowerCase()
  const shown = (rows || []).filter((r) => !q || `${r.name} ${r.cuisine}`.toLowerCase().includes(q))
  return (
    <section className="panel browse" aria-label="Restaurants near you">
      <div className="browse-head">
        <h2>Restaurants near you</h2>
        <input placeholder="Filter" aria-label="Filter restaurants" value={filter} onChange={(e) => setFilter(e.target.value)} />
      </div>
      {note && <p className="warn">{note}</p>}
      {rows && shown.length === 0 && !note && <p className="muted">Nothing matches.</p>}
      <ul>
        {shown.map((r) => (
          <li key={r.id}>
            <button type="button" className="row" aria-expanded={open === r.id} onClick={() => toggle(r.id)}>
              <span className="avatar" aria-hidden="true">{CUISINE_ICON[r.cuisine] || '🍽️'}</span>
              <span className="who"><strong>{r.name}</strong><span className="muted">{r.cuisine} · {r.eta_minutes} min</span></span>
              <span className="stars">★ {r.rating}</span>
            </button>
            {open === r.id && menu?.restaurant.id === r.id && (
              <ul className="dishes">
                {menu.dishes.map((d) => (
                  <li key={d.id}>
                    <button type="button" className="row" onClick={() => onPick(`Order ${d.name} from ${r.name}`)}>
                      <span>{d.name}</span>
                      <span>₹{d.price}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}
