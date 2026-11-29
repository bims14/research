// Invoke the unchanged Drivee Lab engine for validation, and add policy hooks
// to a temporary copy for the counterfactual runs. No product source is written.
import { readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { tmpdir } from 'node:os'

const work = process.env.DRIVEE_WORK || join(tmpdir(), 'drivee-research')
const source = resolve(process.env.DRIVEE_ENGINE || 'boilerplate-fullstack/frontend/src/experiment/engine.ts')
const base = await import(pathToFileURL(source))
const scenarios = Object.values(JSON.parse(readFileSync(join(work, 'scenarios.json'), 'utf8')))
const fitted = JSON.parse(readFileSync(join(work, 'models.json'), 'utf8'))
globalThis.study = { fitted, policy: 'M2', regime: 'stock' }
const extended = process.env.DRIVEE_SIM_MODE === 'extended'
let text = readFileSync(source, 'utf8')
function change(search, replacement) {
  if (text.split(search).length !== 2) throw Error('Engine hook changed; check ' + search)
  text = text.replace(search, replacement)
}
change('return s.orders\n    .filter', 'return study.active(s, time)\n    .filter')
change('draw(c.seed, o.id, \'win\') >= c.winProbability',
       'draw(c.seed, o.id, \'win\') >= study.win(s, w, o, c, time)')
change("if (w.phase !== 'idle' || time % 15 !== 0) return", 
       "if (w.phase !== 'idle' || time % study.step !== 0 || time < s.initialZoneAt) return")
change('  const selected = follows ? ranked[0] : nearest[0]',
       '  const selected = study.select(s, w, c, time, nearest, ranked, follows)')
change('    if (e.time % 30 === 0 || e.time === s.duration) {',
       '    if (study.trace && (e.time % 30 === 0 || e.time === s.duration)) {')
const hookFile = join(work, 'analysis-engine.ts')
writeFileSync(hookFile, text)
const model = await import(pathToFileURL(hookFile))

function lower(orders, time) {
  let a = 0, b = orders.length
  while (a < b) { const m = (a + b) >> 1; if (orders[m].at < time) a = m + 1; else b = m }
  return a
}
function category(key, value) {
  if (value == null) return '?'
  const bins = fitted.bins[key]
  if (bins) return String(bins.filter(x => value >= x).length)
  if (key === 'hour') return String(Math.floor(value / 4))
  return String(value)
}
function predict(name, row) {
  const m = fitted[name]
  const sum = Object.entries(m.features).reduce((v,[k,lookup])=>v+(lookup[category(k,row[k])] ?? 0),0)
  return 1/(1+Math.exp(-(m.calibration[0]+m.calibration[1]*(m.base+m.scale*sum))))
}
const context = new WeakMap()
function index(s) {
  if (!context.has(s)) context.set(s, {
    order: new Map(s.orders.map(o=>[o.id,o])),
    demand: new Map(s.demand.map(d=>[d.zone+'|'+d.at,d])),
    epoch: Math.round((Date.parse(s.shift.start.replace(' ','T')+'Z')-Date.UTC(2025,11,1))/1000)
  })
  return context.get(s)
}
function fields(s, o, t, km) {
  const d = index(s)
  const ts = d.epoch+t
  const closed = Math.floor(ts/900)*900-d.epoch-900
  let last
  for (let i=0; i<4 && !last; i++) last=d.demand.get(o.from+'|'+(closed-i*900))
  return {price:o.price,pickup:km*1000,duration:o.duration,age:t-o.at,
    pressure:last?last.orders/(1+last.drivers):null,premium:0,hour:Math.floor(ts/3600)%24,
    source:'feed',zone:o.from,driver:s.shift.driver}
}
function score(policy,s,w,c,t,card) {
  const o=index(s).order.get(card.orderId)
  const bike=card.pickup/c.speedKmh*3600
  if (policy==='M1') return o.price
  const rideTime=bike+o.duration+5
  if (policy==='M3') return o.price*3600/Math.max(60,rideTime)
  const f=fields(s,o,t,card.pickup)
  const p=predict(policy==='M6'?'win_personal':'win_market',f)
  const q=predict('completion_market',f)
  const z=fitted.zone_value.zone_hour['30']
  const hour=Math.floor(f.hour/4)
  const dest=(z[o.to+'|'+hour]??fitted.zone_value.global['30'])
  const origin=(z[w.zone+'|'+hour]??fitted.zone_value.global['30'])
  const net=card.net+(policy==='M4'?0:dest-origin)
  return (p*q*net*3600)/Math.max(60,p*rideTime+(1-p)*15+5)-c.fixedPerHour
}
const lastOffer = new WeakMap()
Object.assign(study,{
  active:(s,t)=>s.orders.slice(lower(s.orders,t-179),lower(s.orders,t+1)),
  win:(s,w,o,c,t)=>{
    if(!['conditional','cadence_calibrated'].includes(study.regime)) return c.winProbability
    const f=fields(s,o,t,base.pickupKm(s,w.zone,o.from))
    // The stock engine completes every simulated win. Here success means
    // reaching a payable ride (p(win) × p(done|win)); failed wins still consume
    // no service time, which is explicitly discussed in the report.
    return predict('win_market',f)*predict('completion_market',f)
  },
  select:(s,w,c,t,nearest,ranked,follows)=>{
    if(w.strategy==='baseline'||study.policy==='M2') return nearest[0]
    if(study.policy==='Lab') return follows?ranked[0]:nearest[0]
    if(study.uptake<1 && base.draw(c.seed,t,'follow')>=study.uptake) return nearest[0]
    if(study.policy.startsWith('M7') && t-(lastOffer.get(w)??-1e9)<study.cooldown) return
    let candidate,max=-Infinity
    for(const a of nearest) {
      if(study.policy.startsWith('M7_short') && a.pickup>1.5) continue
      const val=score(study.policy,s,w,c,t,a)
      if(val>max || (val===max && candidate && a.orderId.localeCompare(candidate.orderId)<0)) { max=val; candidate=a }
    }
    if(study.policy.startsWith('M7') && max<study.floor) return
    if(candidate) lastOffer.set(w,t)
    return candidate
  },
  trace:false, uptake:1, cooldown:0, floor:0, step:15
})
const columns=['split','shift','driver','day','hour','regime','policy','seed','gross','pickup_km','trip_km','drive_s','line_s',
  'offers','attempts','failed','completed','target_500_s','gross_if_stop500','pickup_if_stop500','drive_if_stop500','offers_if_stop500',
  'attempts_if_stop500','failed_if_stop500','line_if_stop500','history_gross','history_rides','history_pickup','competitor_coverage']
const output=[columns.join(',')]
const policies=[
  ['M1',0,0],['M2',0,0],['M3',0,0],['M4',0,0],['M5',0,0],['M6',0,0],
  ['M7_30',30,0],['M7_60',60,0],['M7_120',120,0],['M7_floor',60,120],['Lab',0,0]
]
const regimes=[['conditional',.28,.7,1],['stock',.65,.7,1],['low_response',.28,.5,.75]]
const added=[['M7_180',180,0],['M7_240',240,0],['M7_300',300,0],['M7_short',0,0],['M7_short60',60,0]]
const checks=extended?['M2','M3','M4','M5','M7_60','M7_120','Lab']:[]
const selected=extended?[...policies.filter(x=>checks.includes(x[0])),...added]:policies
let calibrated=15
function run(s,seed,p,a,u,until,engine=model) {
  const config={...engine.defaults,radius:s.radius,seed,winProbability:p,acceptProbability:a,adherence:u}
  return engine.advanceExperiment({...engine.createExperiment(s,config),running:true},s,until)
}
function append(s,policy,regime,seed,w,p,a,u) {
  const m=w.metrics
  let gross=0, target=null
  const prices=index(s).order
  for(const event of [...w.events].reverse()) {
    if(event.type==='done') {
      gross+=prices.get(event.orderId)?.price??0
      if(gross>=500) { target=event.at;break }
    }
  }
  const stop=target!=null?run(s,seed,p,a,u,target).smart.metrics:m
  output.push([s.study.split,s.shift.id,s.shift.driver,s.study.day,s.study.hour,regime,policy,seed,m.gross,m.emptyKm,m.tripKm,
    m.pickupSeconds+m.tripSeconds,s.duration,m.notifications,m.accepted+m.lost,m.lost,m.completed,target??'',stop.gross,
    stop.emptyKm,stop.pickupSeconds+stop.tripSeconds,stop.notifications,stop.accepted+stop.lost,stop.lost,target??s.duration,
    s.study.history_gross,s.study.history_rides,s.study.history_pickup,s.study.market_competitor_coverage].join(','))
}
const verified=scenarios.find(x=>x.initialZoneAt===0)
if(verified){
  Object.assign(study,{regime:'stock',policy:'M2',trace:false,uptake:1})
  const a=run(verified,42,.65,.7,1,verified.duration,base)
  const b=run(verified,42,.65,.7,1,verified.duration)
  if(JSON.stringify(a.baseline.metrics)!==JSON.stringify(b.baseline.metrics)||
     JSON.stringify(b.smart.metrics)!==JSON.stringify(b.baseline.metrics))
    throw Error('Nearest-order baseline diverges from the unmodified engine')
  console.log('Stock M2 metrics exactly matched on shift',verified.shift.id)
}
if (extended) {
  const trial=[]
  const val=scenarios.filter(x=>x.study.split==='validation')
  for(const step of [15,30,45,60,90,120,180,240]) {
    Object.assign(study,{policy:'M2',regime:'cadence_calibrated',step})
    let gross=0,rides=0,historyGross=0,historyRides=0,zero=0,zeroActual=0
    for(const s of val) {
      for(const seed of [42,73]) {
        const m=run(s,seed,.28,.7,.75,s.duration).smart.metrics
        gross+=m.gross;rides+=m.completed;historyGross+=s.study.history_gross;historyRides+=s.study.history_rides
        zero+=m.gross===0;zeroActual+=s.study.history_gross===0
      }
    }
    const n=2*val.length
    const objective=(gross/historyGross-1)**2+(rides/historyRides-1)**2+((zero-zeroActual)/n)**2
    trial.push({step,objective,n,gross:gross/n,rides:rides/n,zero:zero/n,historyGross:historyGross/n,
      historyRides:historyRides/n,historyZero:zeroActual/n})
  }
  trial.sort((a,b)=>a.objective-b.objective||a.step-b.step)
  calibrated=trial[0].step
  writeFileSync(join(work,'cadence_fit.json'),JSON.stringify({selected_seconds:calibrated,trial},null,2))
  console.log('Selected cadence on validation:',calibrated)
}
const chosenRegimes=extended?[['cadence_calibrated',.28,.7,1],['conditional',.28,.7,1]]:regimes
for(const s of scenarios) {
  for(const [regime,p,a,u] of chosenRegimes) {
    for(const seed of (s.study.split==='test'?[42,73,109]:[42,73])) {
      for(const [policy,cooldown,floor] of selected) {
        if(extended && regime==='conditional' && !added.some(x=>x[0]===policy)) continue
        if(!extended && regime!=='conditional' && !['M2','M3','M4','M5','M7_60','Lab'].includes(policy)) continue
        Object.assign(study,{regime,policy,cooldown,floor,uptake:u,step:regime==='cadence_calibrated'?calibrated:15})
        const result=run(s,seed,p,a,.75,s.duration)
        append(s,policy,regime,seed,result.smart,p,a,.75)
      }
    }
  }
  console.log('simulated',s.study.split,s.shift.id)
}
writeFileSync(join(work,extended?'simulation_extended.csv':'simulation_runs.csv'),output.join('\n')+'\n')
