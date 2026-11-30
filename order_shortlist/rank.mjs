import { createInterface } from 'node:readline'
import { offerRevenue, shortlistOffers } from '../../boilerplate-fullstack/frontend/src/sandbox/engine.ts'

const policy = { pickupSpeedKmh: 25, minimumSeconds: 60 }
const limit = 3
for await (const line of createInterface({ input: process.stdin, crlfDelay: Infinity })) {
  const row = JSON.parse(line)
  if (row.status !== 'linked') {
    process.stdout.write(JSON.stringify(row) + '\n')
    continue
  }
  const cards = row.orders.map(([id, price, duration, pickup]) => ({
    order: { id, price, duration }, pickup, fits: true,
  }))
  const byId = (a, b) => a.order.id.localeCompare(b.order.id)
  const nearest = cards.toSorted((a, b) => a.pickup - b.pickup || byId(a, b)).slice(0, limit)
  const price = cards.toSorted((a, b) => b.order.price - a.order.price || byId(a, b)).slice(0, limit)
  const revenue = shortlistOffers(cards, policy, 'all')
  const hybrid = shortlistOffers(cards, policy)
  const picked = (list) => list.findIndex((card) => card.order.id === row.target) + 1
  const closest = nearest[0]
  const recommended = hybrid[0]
  const score = ({ order, pickup }) => offerRevenue(order.price, pickup, order.duration, policy).perHour / 60
  const mostExpensive = price[0]
  const bestRate = revenue[0]
  const originalRank = cards.findIndex((card) => card.order.id === row.target) + 1
  const hybridRank = picked(hybrid)
  const shortlisted = new Set(hybrid.map((card) => card.order.id))
  const fallbackRank =
    cards.filter((card) => !shortlisted.has(card.order.id)).findIndex((card) => card.order.id === row.target) + 1
  delete row.orders
  process.stdout.write(JSON.stringify({
    ...row, nearest_rank: picked(nearest), price_rank: picked(price), revenue_rank: picked(revenue),
    hybrid_rank: hybridRank, original_rank: originalRank,
    scan_until_target_with_shortlist: hybridRank || hybrid.length + fallbackRank,
    nearest_first_rate: score(closest), nearest_first_pickup_m: closest.pickup,
    price_first_rate: score(mostExpensive), price_first_pickup_m: mostExpensive.pickup,
    revenue_first_rate: bestRate.perHour / 60, revenue_first_pickup_m: bestRate.pickup,
    hybrid_first_rate: recommended.perHour / 60, hybrid_first_pickup_m: recommended.pickup,
  }) + '\n')
}
