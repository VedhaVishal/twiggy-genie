// Pure helpers for the empty-chat screen: suggestion chips (suggest_for_now) and the
// "your usual" card (get_my_usual). Shapes follow contracts/mcp_tools.md tools 10 and 11.
// Everything shown comes from the server; the text a chip fills in is built here from
// ids and names only, never from a restaurant description.

export function chipsFrom(s) {
  if (!s || !Array.isArray(s.restaurants)) return []
  return s.restaurants.slice(0, 4).map((r) => {
    const dish = r.suggested_dishes?.[0]
    return {
      key: r.id,
      label: r.name,
      sub: r.why,
      prompt: dish ? `Order ${dish.name} from ${r.name}` : `Show me the menu at ${r.name}`,
    }
  })
}

/** What the weather did to the list, in one line; '' when it wasn't available. */
export function weatherLine(s) {
  const w = s?.weather
  if (!w) return ''
  const temp = `${Math.round(w.temp_c)}°C`
  if (w.raining) return `🌧️ ${temp}, raining: closer places and hot food first`
  if (w.temp_c >= 33) return `☀️ ${temp}, hot day: lighter food first`
  if (w.temp_c <= 22) return `⛅ ${temp}, cool: hot food first`
  return `⛅ ${temp} near you`
}

export function slotTitle(s) {
  const names = { breakfast: 'Breakfast', lunch: 'Lunch', snacks: 'Snacks', dinner: 'Dinner', late_night: 'Late night' }
  return names[s?.slot] ? `${names[s.slot]} ideas for right now` : 'Ideas for right now'
}

export function usualSummary(u) {
  if (!u || !u.based_on_orders) return { empty: true, dishes: [], restaurants: [], spend: null, hidden: 0 }
  const h = u.hidden || {}
  return {
    empty: false,
    orders: u.based_on_orders,
    dishes: (u.dishes || []).slice(0, 3).map((d) => ({
      key: d.dish?.id || d.dish?.dish_id || d.dish?.name,
      name: d.dish?.name,
      from: d.restaurant_name,
      times: d.times_ordered,
    })),
    restaurants: (u.restaurants || []).slice(0, 2).map((r) => ({ key: r.id, name: r.name })),
    spend: u.typical_spend ? `about ₹${u.typical_spend.median}` : null,
    hidden: (h.unsafe_dishes || 0) + (h.closed_restaurants || 0) + (h.other_city || 0),
  }
}

/** What the "Order my usual" button asks Genie. Genie reads the history itself and previews. */
export const USUAL_PROMPT = 'Order my usual'

/** Up to `n` restaurant picks, never showing the same dish twice (sizes count as one dish). */
export function distinctPicks(s, n = 3) {
  const seen = new Set()
  const out = []
  for (const r of s?.restaurants || []) {
    const base = (d) => d.name.replace(/\s*\(.*?\)/g, '')
    const dish = r.suggested_dishes?.find((d) => !seen.has(base(d)))
    if (!dish) continue // nothing here for this meal
    if (dish) seen.add(base(dish))
    out.push({ r, dish })
    if (out.length === n) break
  }
  return out
}
