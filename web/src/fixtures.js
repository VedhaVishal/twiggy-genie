// Contract-shaped samples (contracts/mcp_tools.md 10-13). Used by the tests; while the server
// side of suggestions and groups is still being built, they are also what `?demo=1` shows.

export const SUGGESTIONS = {
  slot: 'lunch',
  ist_time: '12:40',
  restaurants: [
    {
      id: 'R017', name: 'Masala Kitchen 17', cuisine: 'North Indian', rating: 4.7, is_open: true,
      eta_minutes: 23, distance_km: 2.6, why: 'Lunch pick · 4.7★ · 23 min · open now',
      suggested_dishes: [{ id: 'D0510', name: 'Paneer Butter Masala', price: 286 }],
    },
    {
      id: 'R085', name: 'Sweet Corner 85', cuisine: 'South Indian', rating: 4.6, is_open: true,
      eta_minutes: 24, distance_km: 3.1, why: 'Lunch pick · 4.6★ · 24 min',
      suggested_dishes: [],
    },
  ],
  weather: null,
  notes: [],
}

export const USUAL = {
  based_on_orders: 4,
  dishes: [
    { dish: { id: 'D2114', name: 'Mysore Masala Dosa' }, restaurant_id: 'R085', restaurant_name: 'Sweet Corner 85', times_ordered: 3, total_qty: 3 },
  ],
  restaurants: [{ id: 'R085', name: 'Sweet Corner 85', orders: 3 }],
  typical_spend: { median: 272, min: 180, max: 340 },
  hidden: { unsafe_dishes: 1, closed_restaurants: 0, other_city: 0 },
}

export const GROUP = {
  group_id: 'g1', owner_name: 'Asha', you_are_owner: false, restaurant_id: 'R017', restaurant_name: 'Masala Kitchen 17',
  status: 'OPEN', expires_at: '2026-12-22T10:00:00Z', order_id: null, order_status: null,
  members: [
    { member_no: 1, name: 'Asha', is_owner: true, subtotal: 286 },
    { member_no: 2, name: 'Guest 2', is_owner: false, subtotal: 228 },
  ],
  lines: [
    { member_no: 1, added_by: 'Asha', mine: false, dish_id: 'D0510', name: 'Paneer Butter Masala', qty: 1, unit_price: 286, line_total: 286 },
    { member_no: 2, added_by: 'Guest 2', mine: true, dish_id: 'D0511', name: 'Kadai Paneer', qty: 1, unit_price: 228, line_total: 228 },
  ],
}

export const GROUP_CART = { restaurant_id: 'R017', restaurant_name: 'Masala Kitchen 17', lines: GROUP.lines, total: 514, eta_minutes: 23 }
