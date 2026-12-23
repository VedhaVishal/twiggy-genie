// Web Mercator maths for the small delivery map (OpenStreetMap tiles, no library).
const TILE = 256

export function project(lat, lng, zoom) {
  const size = TILE * 2 ** zoom
  const sin = Math.sin((lat * Math.PI) / 180)
  return { x: ((lng + 180) / 360) * size, y: (0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * size }
}

/** The closest zoom at which both points fit in the box, plus the tiles to draw and where. */
export function view(a, b, width, height, pad = 36) {
  let zoom = 16
  let pa, pb
  do {
    pa = project(a.lat, a.lng, zoom)
    pb = project(b.lat, b.lng, zoom)
    if (Math.abs(pa.x - pb.x) <= width - 2 * pad && Math.abs(pa.y - pb.y) <= height - 2 * pad) break
  } while (--zoom > 3)
  const left = (pa.x + pb.x) / 2 - width / 2
  const top = (pa.y + pb.y) / 2 - height / 2
  const tiles = []
  for (let x = Math.floor(left / TILE); x * TILE < left + width; x++) {
    for (let y = Math.floor(top / TILE); y * TILE < top + height; y++) {
      tiles.push({ key: `${zoom}/${x}/${y}`, left: x * TILE - left, top: y * TILE - top })
    }
  }
  const pin = (p) => ({ x: p.x - left, y: p.y - top })
  return { zoom, tiles, a: pin(pa), b: pin(pb) }
}
