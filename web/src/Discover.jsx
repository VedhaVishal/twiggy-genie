import { useEffect, useState } from 'react'
import { api } from './api.js'
import { USUAL_PROMPT, chipsFrom, slotTitle, usualSummary } from './discover.js'
import { SUGGESTIONS, USUAL } from './fixtures.js'

// Shown on an empty chat. Each part hides itself if its endpoint isn't there yet or fails:
// the chat must never be blocked by a nice-to-have. `?demo=1` shows contract fixtures.
export default function Discover({ token, onPick, onStartGroup }) {
  const demo = typeof location !== 'undefined' && new URLSearchParams(location.search).has('demo')
  const [sugg, setSugg] = useState(demo ? SUGGESTIONS : null)
  const [usual, setUsual] = useState(demo ? USUAL : null)

  useEffect(() => {
    if (demo) return
    let live = true
    api('/api/suggestions/now?limit=4', { token }).then((r) => live && setSugg(r)).catch(() => {})
    api('/api/me/usual', { token }).then((r) => live && setUsual(r)).catch(() => {})
    return () => { live = false }
  }, [token, demo])

  const chips = chipsFrom(sugg)
  const u = usualSummary(usual)
  return (
    <div className="discover">
      {!u.empty && (
        <section className="card usual" aria-label="Your usual">
          <h3>Your usual</h3>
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
      {chips.length > 0 && (
        <section aria-label="Suggestions">
          <h3>{slotTitle(sugg)}</h3>
          <div className="chips">
            {chips.map((c) => (
              <button key={c.key} className="chip" onClick={() => onPick(c.prompt)}>
                <strong>{c.label}</strong>
                <span className="muted">{c.sub}</span>
              </button>
            ))}
          </div>
          {sugg.notes?.length > 0 && <p className="muted">{sugg.notes[0]}</p>}
        </section>
      )}
      <p><button onClick={onStartGroup}>Start a group order</button></p>
    </div>
  )
}
