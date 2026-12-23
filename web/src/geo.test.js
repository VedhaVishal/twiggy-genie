import test from 'node:test'
import assert from 'node:assert/strict'
import { view } from './geo.js'

test('both pins land inside the box and the tiles cover it', () => {
  const v = view({ lat: 12.9716, lng: 77.5946 }, { lat: 13.03, lng: 77.64 }, 220, 180)
  for (const p of [v.a, v.b]) assert.ok(p.x >= 30 && p.x <= 190 && p.y >= 30 && p.y <= 150)
  assert.ok(Math.min(...v.tiles.map((t) => t.left)) <= 0)
  assert.ok(Math.max(...v.tiles.map((t) => t.left + 256)) >= 220)
})

test('the same point twice still gives a map', () => {
  const home = { lat: 19.07, lng: 72.87 }
  assert.equal(view(home, home, 220, 180).zoom, 16)
})
