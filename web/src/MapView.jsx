import { useEffect, useState } from 'react'
import { api } from './api.js'
import { view } from './geo.js'

const W = 220
const H = 180

/** Where the food comes from and where it goes. Shows nothing if the lookup fails. */
export default function MapView({ token, query }) {
  const [data, setData] = useState(null)
  useEffect(() => {
    let live = true
    api(`/api/map?${query}`, { token }).then((d) => live && setData(d)).catch(() => live && setData(null))
    return () => { live = false }
  }, [token, query])
  if (!data) return null

  const v = view(data.restaurant, data.home, W, H)
  return (
    <figure className="map">
      <div className="map-box" style={{ width: W, height: H }} role="img" aria-label={`Map: ${data.restaurant.name}, ${data.distance_km} km from you`}>
        {v.tiles.map((t) => (
          <img key={t.key} src={`https://tile.openstreetmap.org/${t.key}.png`} alt="" style={{ left: t.left, top: t.top }} />
        ))}
        <svg width={W} height={H} aria-hidden="true">
          <line x1={v.a.x} y1={v.a.y} x2={v.b.x} y2={v.b.y} />
        </svg>
        <span className="pin" style={{ left: v.a.x, top: v.a.y }}>🍽️</span>
        <span className="pin" style={{ left: v.b.x, top: v.b.y }}>🏠</span>
      </div>
      <figcaption>{data.deliver_to && <>To {data.deliver_to}<br /></>}{data.distance_km} km away · <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© OpenStreetMap</a></figcaption>
    </figure>
  )
}
