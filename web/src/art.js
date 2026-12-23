// The photo file for a dish name, if one fits (rules in photos.js).
import { photoKey } from './photos.js'

const PHOTOS = import.meta.glob('./assets/food/*.webp', { eager: true, query: '?url', import: 'default' })

export const photoFor = (name) => PHOTOS[`./assets/food/${photoKey(name)}.webp`]
