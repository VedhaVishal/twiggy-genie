import { useEffect, useState } from 'react'
import { api } from './api.js'
import { photoKey } from './photos.js'
import { USUAL_PROMPT, chipsFrom, distinctPicks, slotTitle, usualSummary } from './discover.js'
import { SUGGESTIONS, USUAL } from './fixtures.js'

// Shown on an empty chat. Each part hides itself if its endpoint isn't there yet or fails:
// the chat must never be blocked by a nice-to-have. `?demo=1` shows contract fixtures.
// built by Vite; node tests never import this file
const PHOTOS = import.meta.glob('./assets/food/*.webp', { eager: true, import: 'default' })
const photoFor = (name) => PHOTOS[`./assets/food/${photoKey(name)}.webp`]

const ICONS = [
  [/biryani|rice|pulao/i, '🍛'], [/pizza/i, '🍕'], [/burger/i, '🍔'], [/noodle|chow|pasta/i, '🍜'],
  [/dosa|idli|uttapam|roti|naan|paratha|wrap|roll/i, '🫓'], [/chai|coffee|lassi|juice|shake/i, '🥤'],
  [/jamun|ice|cake|kheer|halwa|rasmalai/i, '🍨'], [/chicken|mutton|fish|prawn|egg/i, '🍗'], [/paneer|dal|curry|masala/i, '🍲'],
]
const iconFor = (name = '') => ICONS.find(([re]) => re.test(name))?.[1] || '🍽️'

export default function Discover({ token, onPick, onStartGroup, only }) {
  const demo = typeof location !== 'undefined' && new URLSearchParams(location.search).has('demo')
  const [sugg, setSugg] = useState(demo ? SUGGESTIONS : null)
  const [usual, setUsual] = useState(demo ? USUAL : null)

  useEffect(() => {
    if (demo) return
    let live = true
    api('/api/suggestions/now?limit=10', { token }).then((r) => live && setSugg(r)).catch(() => {})
    api('/api/me/usual', { token }).then((r) => live && setUsual(r)).catch(() => {})
    return () => { live = false }
  }, [token, demo])

  const chips = chipsFrom(sugg)
  const u = usualSummary(usual)
  return (
    <div className="discover">
      {!u.empty && (
        <section className="panel usual" aria-label="Your usual">
          <h2>Your usual</h2>
          <ul>
            {u.dishes.map((d) => (
              <li key={d.key}>{d.name} <span className="muted">from {d.from} · ordered {d.times}×</span></li>
            ))}
          </ul>
          {u.spend && <p className="muted">You usually spend {u.spend}.</p>}
          {u.hidden > 0 && <p className="muted">{u.hidden} past item(s) are hidden because they no longer suit your profile or aren’t available.</p>}
          <button className="primary" onClick={() => onPick(USUAL_PROMPT)}>Order my usual</button>
        </section>
      )}
      {only !== 'usual' && chips.length > 0 && (
        <section aria-label="Suggestions">
          <h2>🔥 {slotTitle(sugg)}</h2>
          <div className="picks">
            {distinctPicks(sugg).map(({ r, dish }) => {
              const prompt = dish ? `Order ${dish.name} from ${r.name}` : `Show me the menu at ${r.name}`
              return (
                <article key={r.id} className="pick">
                  <div className="art" aria-hidden="true">{photoFor(dish?.name) ? <img src={photoFor(dish.name)} alt="" /> : iconFor(dish?.name)}{r.rating && <small>★ {r.rating}</small>}</div>
                  <h3>{dish?.name || r.name}</h3>
                  <p className="muted">{r.name} · {r.why}</p>
                  <div className="buy">
                    <strong>{dish?.price ? `₹${dish.price}` : ''}</strong>
                    <button type="button" onClick={() => onPick(prompt)}>Order →</button>
                  </div>
                </article>
              )
            })}
          </div>
          {sugg.notes?.length > 0 && <p className="muted">{sugg.notes[0]}</p>}
        </section>
      )}
      {only !== 'usual' && <p><button onClick={onStartGroup}>👥 Start a group order</button></p>}
    </div>
  )
}
