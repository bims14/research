// Replay the shipped engine. The temporary copy only skips UI sampling and indexes lookups.
import { readFileSync, writeFileSync, rmSync, createReadStream } from 'node:fs'
import { createInterface } from 'node:readline'
import { pathToFileURL } from 'node:url'
import { join, resolve } from 'node:path'

const [source, input, output, work] = process.argv.slice(2)
const original = await import(pathToFileURL(resolve(source)))
const patchPath = join(work, `indexed-legacy-${process.pid}.ts`)
let code = readFileSync(source, 'utf8')
function replace(before, after) {
  if (code.split(before).length !== 2) throw new Error('Changed source around: ' + before)
  code = code.replace(before, after)
}
replace("  return s.orders\n    .filter((o) => available(o, time, w)", "  return comparisonWindow(s, time)\n    .filter((o) => available(o, time, w)")
replace("s.orders.find((o) => o.id === w.current)", "comparisonOrder(s, w.current)")
replace("s.orders.find((o) => o.id === card.orderId)", "comparisonOrder(s, card.orderId)")
replace("const past = s.demand\n    .filter((slot) => slot.zone === zone", "const past = comparisonDemand(s, zone)\n    .filter((slot) => slot.zone === zone")
replace("s.demand.some((slot) => slot.zone === o.to", "comparisonDemand(s, o.to).some((slot) => slot.zone === o.to")
code += `
const comparisonIndex = new WeakMap()
function comparisonData(s) {
  if (!comparisonIndex.has(s)) {
    const demand = new Map()
    for (const row of s.demand) {
      if (!demand.has(row.zone)) demand.set(row.zone, [])
      demand.get(row.zone).push(row)
    }
    comparisonIndex.set(s, { demand, orders: new Map(s.orders.map(o => [o.id, o])) })
  }
  return comparisonIndex.get(s)
}
function comparisonDemand(s, zone) { return comparisonData(s).demand.get(zone) ?? [] }
function comparisonOrder(s, id) { return comparisonData(s).orders.get(id) }
function comparisonWindow(s, t) {
  const orders = s.orders
  const upper = (x) => {
    let a = 0, b = orders.length
    while (a < b) {
      const m = (a+b) >>> 1
      if (orders[m].at <= x) a = m+1
      else b = m
    }
    return a
  }
  return orders.slice(upper(t-180), upper(t))
}
export { simulateSecond }
`
writeFileSync(patchPath, code)
const indexed = await import(pathToFileURL(patchPath))
rmSync(patchPath)

const lines = createInterface({ input:createReadStream(input), crlfDelay:Infinity })
const all = []
let checked = 0
let total = 0
for await (const line of lines) {
  const {scenario, info, check} = JSON.parse(line)
  const worlds = ['baseline','smart']
  for (const seed of info.seeds) {
    const config = {...original.defaults, seed, radius:scenario.radius}
    const e = indexed.createExperiment(scenario, config)
    for (let t=1; t<=scenario.duration; t++) {
      for (const w of worlds) indexed.simulateSecond(scenario,e[w],config,t)
    }
    if (check) {
      const ref = original.createExperiment(scenario,config)
      const out = original.advanceExperiment({...ref,running:true},scenario,scenario.duration)
      for (const w of worlds) {
        if (JSON.stringify(out[w]) !== JSON.stringify(e[w])) throw Error(`Replay mismatch ${info.shift} ${seed} ${w}`)
      }
      checked++
    }
    for (const w of worlds) {
      const m=e[w].metrics
      all.push({shift:info.shift,driver:info.driver,split:info.split,day:info.day,seed,
        system:`legacy_${w}`,hours:info.hours,gross:m.gross,rides:m.completed,
        bids:m.accepted+m.lost,pickup:m.emptyKm,drive:m.pickupSeconds+m.tripSeconds,
        offers:m.notifications,started_at:info.initial})
    }
  }
  total++
}
writeFileSync(output, JSON.stringify({total,checked,rows:all}))
console.log(`Legacy day replay: ${total} shifts, ${checked} seed checks against unmodified engine`)
