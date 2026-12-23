import test from 'node:test'
import assert from 'node:assert/strict'
import { photoKey } from './photos.js'

test('photos match the dish, and nothing is shown when none fits', () => {
  assert.equal(photoKey('Mysore Masala Dosa'), 'dosa')
  assert.equal(photoKey('Idli Sambar (Combo)'), 'idli')
  assert.equal(photoKey('Hyderabadi Chicken Biryani'), 'biryani')
  assert.equal(photoKey('Paneer Tikka Salad'), 'salad')
  assert.equal(photoKey('Veg Dum Biryani'), null)
  assert.equal(photoKey('Paneer Biryani'), null)
  assert.equal(photoKey('Vada Pav'), null)
})

test('butter chicken photo is not used for other chicken dishes', () => {
  assert.equal(photoKey('Butter Chicken (Large)'), 'chicken')
  assert.equal(photoKey('Chicken Kathi Roll'), null)
  assert.equal(photoKey('Kung Pao Chicken'), null)
})
