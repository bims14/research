// Drivee Lab research harness. Product source is read, never written.
import { createReadStream, createWriteStream, readFileSync, writeFileSync, unlinkSync } from 'node:fs'
import { createInterface } from 'node:readline'
import { resolve, join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { makePlanner, numericalChecks, offeredRate } from './bellman.mjs'

const work=process.env.OPTIMAL_WORK??'/tmp/drivee-optimal'
const output=process.env.OPTIMAL_OUT??'research/optimal_order_selection'
const enginePath=resolve(process.env.DRIVEE_ENGINE??'boilerplate-fullstack/frontend/src/experiment/engine.ts')
const base=await import(pathToFileURL(enginePath))
const get=(name,dir=work)=>JSON.parse(readFileSync(join(dir,name),'utf8'))
const put=(name,obj)=>writeFileSync(join(output,name),JSON.stringify(obj,null,2)+'\n')
const geo=get('geography.json'), data=get('bid_models.json'), kernel=get('arrival_kernel.json')
const service=get('service_model.json',output)
const mode=process.argv[2]??'calibrate'
globalThis.study={}
let edited=readFileSync(enginePath,'utf8')
function hook(substr,replacement){
  if(edited.split(substr).length!==2) throw Error('Engines differ at research hook: '+substr)
  edited=edited.replace(substr,replacement)
}
hook('const o = s.orders.find((o) => o.id === w.current)','const o = study.order(s,w.current)')
hook("const marketOpen = available(o, time, { ...w, seen: w.seen.filter((id) => id !== o.id) })",
     "const marketOpen = study.marketOpen(s,w,o,time)")
hook("} else if (!marketOpen || draw(c.seed, o.id, 'win') >= c.winProbability) {",
     "} else if (!study.success(s,w,o,c,time,marketOpen)) {")
hook('Math.ceil((km / c.speedKmh) * 3600)','study.pickupSeconds(km,c)')
hook("w.until = time + Math.max(1, o.duration)\n      w.movement = { from: o.from, to: o.to, start: time, duration: Math.max(1, o.duration), km: o.distance }",
     "const journey = study.rideSeconds(o)\n      w.until = time + journey\n      w.movement = { from: o.from, to: o.to, start: time, duration: journey, km: o.distance }")
hook("note(w, time, 'done', o.id, \`Поездка завершена · \${o.price} ₽\`)",
     "note(w, time, 'done', o.id, \`Поездка завершена · \${o.price} ₽\`)\n      study.finished(w,time)")
const head="  if (w.phase !== 'idle' || time % 15 !== 0) return"
const tail="  if (!selected) return"
const start=edited.indexOf(head), end=edited.indexOf(tail,start)
if(start<0||end<0||edited.indexOf(head,start+1)!==-1)throw Error('Missing policy region')
edited=edited.slice(0,start)+
  "  if(w.phase !== 'idle' || !study.mayDecide(s,w,time)) return\n  const selected=study.select(s,w,c,time)\n  const follows=false\n"
  +edited.slice(end)
hook("    simulateSecond(s, e.baseline, e.config, e.time)","    if(study.runBoth) simulateSecond(s, e.baseline, e.config, e.time)")
hook('    if (e.time % 30 === 0 || e.time === s.duration) {','    if (false) {')
const hookPath=join(work,'replay-engine-'+process.pid+'.ts')
writeFileSync(hookPath,edited)
const engine=await import(pathToFileURL(hookPath))
unlinkSync(hookPath)

async function* scenarios(split){
  const rows=createInterface({input:createReadStream(join(work,'scenarios.ndjson')),crlfDelay:Infinity})
  for await(const line of rows){
    if(!line)continue
    const s=JSON.parse(line)
    if(!split || s.study.split===split)yield Object.assign(s,geo)
  }
}
const cat=(name,x)=>{
  if(x==null)return '?'
  const a=data.bins[name]
  if(a){let i=0;while(i<a.length&&x>=a[i])i++;return String(i)}
  return name==='hour'?String(Math.floor(x/4)):String(x)
}
function model(name,row){
  const fitted=data.models[name], m=fitted.model
  let r=m.base
  for(const f in m.features)r+=m.scale*(m.features[f][cat(f,row[f])]??0)
  const [a,b]=fitted.curve
  let i=0
  while(i<a.length-1 && r>=a[i+1])i++
  if(r<=a[0])return b[0]
  if(i>=a.length-1)return b[i]
  return b[i]+(b[i+1]-b[i])*(r-a[i])/(a[i+1]-a[i])
}
const scaleOdds=(p,k)=>p*k/(1-p+p*k)
function pred(row,p){
  return {win:scaleOdds(model('win',row),p.winScale),complete:model('complete',row)}
}
function pressureBand(v){return v==null?-1:v<.4?0:v<1?1:2}
const index=new WeakMap()
function dataFor(s){
  if(!index.has(s)){
    const d=new Map(s.demand.map(x=>[x.zone+'|'+x.at,x.orders/(1+x.drivers)]))
    index.set(s,{market:d,orders:new Map(s.orders.map(o=>[o.id,o])),
      score:new Map()})
  }
  return index.get(s)
}
function marketFor(s,z,t){
  const bin=Math.floor((s.epoch+t)/900)*900-s.epoch-900
  const m=dataFor(s).market
  for(let i=0;i<4;i++){const value=m.get(z+'|'+(bin-i*900));if(value!==undefined)return value}
  return null
}
function priorDuration(o,env){
  if(!env.duration)return Math.max(1,o.duration)
  const scale=service.ride_scale_by_upper_bound_sec.find(([bin])=>o.duration<bin)?.[1]??1
  return Math.max(1,Math.round(o.duration*scale*env.serviceScale))
}
function lengths(o,km,env){
  const speed=env.duration?service.pickup_speed_kmh:25
  return {response:5,pickup:Math.max(1,Math.ceil(km/speed*3600)),ride:priorDuration(o,env),
      fail:env.win?Math.round(service.loss_hold_s*env.waitScale):5,
      abort:Math.round(service.abort_hold_s*env.waitScale)}
}
function mark(row,z,band,m,env){
  const [price,pickup,ride,ride_m,from,to,age]=row
  const offer={price,pickup:pickup/1000,duration:ride,distance:ride_m/1000,to,from,age}
  offer.serv=lengths(offer,offer.pickup,env)
  offer.p=env.win?pred({price,pickup,duration:ride,age,hour:band*4,zone:from,
    premium:0,source:'feed',pressure:m<0?null:[.2,.65,1.5][m]},env):{win:.65,complete:1}
  return offer
}
const planner=makePlanner(kernel,geo.zones,mark)
function lower(s,t){
  let low=0,high=s.orders.length
  while(low<high){const m=(low+high)>>1;if(s.orders[m].at<t)low=m+1;else high=m}
  return low
}
function quote(s,o,km,t,env){
  const p=dataFor(s).score
  const band=Math.floor((s.epoch+t)/3600)%24
  const pressure=marketFor(s,o.from,t)
  const key=[o.id,Math.round(km*1000),Math.floor((t-o.at)/15),band,pressureBand(pressure),env.winScale].join('|')
  if(p.has(key))return p.get(key)
  const row={price:o.price,pickup:Math.round(km*1000),duration:o.duration,
      age:Math.max(0,t-o.at),hour:band,zone:o.from,premium:0,source:'feed',pressure}
  const value=pred(row,env)
  if(p.size>25000)p.clear()
  p.set(key,value);return value
}
const extras=new WeakMap()
function record(w){
  if(!extras.has(w))extras.set(w,{blocked:0,stopped:null,bids:0,loss:0,aborts:0,seen:new Set()})
  return extras.get(w)
}
const bit={clock:1,availability:2,win:4,duration:8,wait:16}
const stock={step:15,visibility:1,winScale:1,serviceScale:1,reentry:0}
let cfg, current, mask=31
function environment(p,m,shock,policy){
  const x={
    ...stock, step:(m&bit.clock)?p.step:15,visibility:(m&bit.availability)?p.visibility:1,
    winScale:(m&bit.win)?p.winScale:1,serviceScale:(m&bit.duration)?p.serviceScale:1,
    reentry:(m&bit.wait)?p.reentry:0,
    win:!!(m&bit.win),duration:!!(m&bit.duration),wait:!!(m&bit.wait),availability:!!(m&bit.availability),
    costKm:10,commission:.05,fixedPerHour:0,intensity:1,competition:1,waitScale:1,opportunityPerHour:320,
    ...shock
  }
  x.reentry=Math.round(x.reentry*x.waitScale)
  x.penalty=policy.penalty
  x.signature=JSON.stringify(x)
  return x
}
function visible(s,o,t,c){
  if(o.at>t || t-o.at>=Math.max(30,Math.floor(180/cfg.competition)))return false
  if(o.cancelAt!==undefined && o.cancelAt<=t)return false
  if(o.competitorAt!==undefined && o.competitorAt<=t)return false
  if(cfg.availability || cfg.intensity!==1){
    if(base.draw(c.seed,s.shift.id,o.id,'offered_market')>=Math.min(1,cfg.visibility*cfg.intensity))return false
  }
  return true
}
function candidates(s,w,t,c){
  const e=record(w)
  const out=[]
  const lookback=Math.max(30,Math.floor(180/cfg.competition))
  const lo=lower(s,t-lookback+1),hi=lower(s,t+1)
  for(let i=lo;i<hi;i++){
    const o=s.orders[i]
    if(e.seen.has(o.id)||!visible(s,o,t,c))continue
    const km=base.pickupKm(s,w.zone,o.from)
    if(!Number.isFinite(km)||km>c.radius)continue
    out.push({o,km})
  }
  out.sort((a,b)=>a.km-b.km||a.o.id.localeCompare(b.o.id))
  return out
}
function choices(s,w,t,c,offers){
  return offers.slice(0,12).map(({o,km})=>({ ...o,pickup:km,serv:lengths(o,km,cfg),
      p:cfg.win?quote(s,o,km,t,cfg):{win:.65,complete:1}}))
}
const nearest={name:'nearest'}
Object.assign(study,{
  order:(s,id)=>dataFor(s).orders.get(id),
  runBoth:false,
  mayDecide:(s,w,t)=>{
    const x=record(w)
    return t>=s.initialZoneAt && t%xClock()===0 && t>=x.blocked && x.stopped==null
  },
  marketOpen:(s,w,o,t)=>visible(s,o,t,current),
  pickupSeconds:(km,c)=>Math.max(1,Math.ceil(km/(cfg.duration?service.pickup_speed_kmh:25)*3600)),
  rideSeconds:(o)=>priorDuration(o,cfg),
  finished:(w,t)=>{if(cfg.wait)record(w).blocked=Math.max(t,record(w).blocked,t+cfg.reentry)},
  success:(s,w,o,c,t,live)=>{
    const a=record(w); a.bids++
    if(!live){a.loss++;if(cfg.wait)a.blocked=t+Math.round(15*cfg.waitScale);return false}
    const p=cfg.win?quote(s,o,base.pickupKm(s,w.zone,o.from),Math.max(0,t-5),cfg):
      {win:scaleOdds(c.winProbability,cfg.winScale),complete:1}
    if(base.draw(c.seed,o.id,'win')>=p.win){
      a.loss++
      if(cfg.wait)a.blocked=t+Math.round(service.loss_hold_s*cfg.waitScale)
      return false
    }
    if(base.draw(c.seed,o.id,'complete')>=p.complete){
      a.aborts++
      if(cfg.wait)a.blocked=t+Math.round(service.abort_hold_s*cfg.waitScale)
      return false
    }
    return true
  },
  select:(s,w,c,t)=>{
    const xs=candidates(s,w,t,c)
    let pick
    const env=current.policy
    if(env.name==='nearest')pick=xs[0]?{id:xs[0].o.id,pickup:xs[0].km}:null
    else{
      const cand=choices(s,w,t,c,xs)
      const left=s.duration-t
      const band=Math.floor((s.epoch+t)/14400)%6
      const market=pressureBand(marketFor(s,w.zone,t))
      if(env.name==='rate'||env.name.startsWith('static')||env.name.startsWith('dynamic')){
        const floor=env.name==='rate'?0:env.static??(planner.rateThreshold(w.zone,band,market,cfg)*env.dynamic*
          Math.min(1.10,.65+left/7200))
        let best=-Infinity
        for(const x of cand){
          const v=offeredRate(x,x.serv)
          if(v>best && v>=floor){best=v;pick=x}
        }
      }else{
        const decision=planner.choose(cand,w.zone,left,band,market,cfg,env.name==='reservation'?'reserve':'smdp')
        if(decision.stop){record(w).stopped=t}
        pick=decision.candidate
      }
    }
    if(!pick)return
    record(w).seen.add(pick.id)
    // Only proposal fields consumed by the real engine are needed.
    return {orderId:pick.id,pickup:pick.pickup,net:0,rate:0,nextWait:0,reason:'research policy'}
  },
})
function xClock(){return cfg.step}
function run(s,seed,p,policy=nearest,m=31,shock={},both=false){
  cfg=environment(p,m,shock,policy)
  current={...engine.defaults,seed,radius:s.radius,costPerKm:cfg.costKm,commission:cfg.commission,
    speedKmh:25,policy,adherence:0}
  study.runBoth=both
  const state=engine.advanceExperiment({...engine.createExperiment(s,current),running:true},s,s.duration)
  const w=state.smart, e=record(w)
  return {gross:w.metrics.gross,rides:w.metrics.completed,pickup:w.metrics.emptyKm,tripKm:w.metrics.tripKm,
    drive:w.metrics.pickupSeconds+w.metrics.tripSeconds,offers:w.metrics.notifications,bids:e.bids,
    loss:e.loss,aborts:e.aborts,line:e.stopped??s.duration,history:s.study.gross}
}
function assess(records){
  const tags=['gross','rides','pickup','drive','bids']
  const ans={}
  for(const k of tags){
    let observed=0,predict=0
    for(const x of records){
      predict+=x.sim[k]
      observed+=x.s.study[k==='rides'?'completed':k==='bids'?'attempts':k]
    }
    ans[k]={actual:observed/records.length,simulated:predict/records.length}
  }
  const zeros=records.filter(x=>!x.sim.gross).length/records.length
  const historical=records.filter(x=>!x.s.study.gross).length/records.length
  ans.zero={actual:historical,simulated:zeros}
  let loss=0
  for(const [k,z] of Object.entries(ans)){
    loss+=k==='zero'?5*(z.simulated-z.actual)**2:
      (k==='gross'?2:k==='rides'?2:k==='bids'?.5:1)*(Math.log((z.simulated+1e-3)/(z.actual+1e-3)))**2
  }
  return {loss,metrics:ans}
}
const valSeeds=[311,677,1307],testSeeds=[311,677,1307,1777,2311,2969]
const policyList=[
  nearest,{name:'rate'},{name:'static700',static:700},{name:'static1000',static:1000},
  {name:'static1300',static:1300},{name:'dynamic85',dynamic:.85},{name:'dynamic110',dynamic:1.1},
  {name:'reservation'},{name:'smdp'},{name:'smdp_gross',penalty:{metric:'none',lambda:0}},
]
const grid={drive:[1,3,7,12],pickup:[10,30,65,120],bids:[5,20,50,110],line:[.5,1.5,3,6]}
for(const [metric,vals] of Object.entries(grid))for(const lambda of vals)policyList.push({name:'smdp_'+metric+'_'+lambda,penalty:{metric,lambda}})

const recordsHeader='split,regime,policy,mask,shift,driver,seed,gross,rides,pickup,tripKm,drive,offers,bids,loss,aborts,line,history,history_rides,history_pickup,history_bids,history_drive\n'
function row(s,regime,p,m,seed,x){
  return [s.study.split,regime,p.name,m,s.shift.id,s.shift.driver,seed,x.gross,x.rides,x.pickup,x.tripKm,
    x.drive,x.offers,x.bids,x.loss,x.aborts,x.line,x.history,s.study.completed,s.study.pickup,s.study.attempts,s.study.drive].join(',')+'\n'
}
async function loadValve(){const xs=[];for await(const s of scenarios('validation'))xs.push(s);return xs}
if(mode==='calibrate'){
  const val=await loadValve(), evaluated=[]
  const same={...(val.find(s=>s.initialZoneAt===0)??val[0]),initialZoneAt:0}
  if(same){
    cfg=environment(stock,0,{},nearest)
    current={...base.defaults,radius:same.radius,seed:311,policy:nearest}
    const st=base.advanceExperiment({...base.createExperiment(same,current),running:true},same,same.duration)
    const fast=run(same,311,stock,nearest,0)
    for(const [a,b] of [['gross','gross'],['rides','completed'],['pickup','emptyKm']]){
      if(Math.abs(fast[a]-st.baseline.metrics[b])>1e-7)throw Error('Unexpected change in stock baseline '+a)
    }
  }
  let parameters={step:90,visibility:.4,winScale:.8,serviceScale:1,reentry:45}
  const evaluate=(p)=>{
    const records=val.flatMap(s=>valSeeds.slice(0,2).map(seed=>({s,sim:run(s,seed,p)})))
    const x=assess(records)
    evaluated.push({parameters:{...p},...x})
    return x
  }
  const fields={step:[30,60,90,120,150,180],visibility:[.18,.32,.45,.6,.8],winScale:[.45,.7,1,1.25],
    serviceScale:[.80,1,1.2],reentry:[0,30,60,100,160]}
  let best=evaluate(parameters).loss
  for(let pass=0;pass<2;pass++){
    for(const [field,values] of Object.entries(fields)){
      let selected=parameters
      for(const v of values){
        if(v===parameters[field])continue
        const p={...parameters,[field]:v}
        const loss=evaluate(p).loss
        if(loss<best){best=loss;selected=p}
      }
      parameters=selected
    }
    console.log('calibration pass',pass,parameters,best)
  }
  put('environment_calibration.json',{parameters,loss:best,calibration_shifts:val.length,seeds:valSeeds.slice(0,2),
    verified_stock_shift:same?.shift.id??null,numerical_checks:numericalChecks(),trials:evaluated})
}else if(mode==='policy_validation'){
  const p=get('environment_calibration.json',output).parameters
  const sink=createWriteStream(join(work,'policy_validation.csv'))
  sink.write(recordsHeader)
  const val=await loadValve()
  for(const policy of policyList){
    for(const s of val)for(const seed of valSeeds) sink.write(row(s,'normal',policy,31,seed,run(s,seed,p,policy)))
    console.log('validation',policy.name)
  }
  sink.end()
}else if(mode==='test'||mode==='ablation'){
  const p=get('environment_calibration.json',output).parameters
  const dos=mode==='test'?get('policy_selection.json',output):null
  const preset=dos?policyList.filter(o=>dos.test_policies.includes(o.name)):[]
  const baseShocks={normal:{},low_win:{winScale:p.winScale*.7},high_win:{winScale:p.winScale*1.3},
    congestion:{competition:1.4},free_market:{competition:.75},slow_search:{waitScale:1.5},
    fast_search:{waitScale:.65},low_intensity:{intensity:.65},high_intensity:{intensity:1.35},
    costly:{costKm:18,commission:.12},cheap:{costKm:5,commission:0}}
  const sink=createWriteStream(join(work,mode==='test'?'policy_test.csv':'ablation.csv'))
  sink.write(recordsHeader)
  if(mode==='ablation'){
    for await(const s of scenarios('test')){
      for(let m=0;m<32;m++)for(const seed of testSeeds.slice(0,2)){
        sink.write(row(s,'ablation',nearest,m,seed,run(s,seed,p,nearest,m)))
      }
      if(Number(s.shift.id)%19===0)console.log(mode,'shift',s.shift.id)
    }
  }else{
    for(const [regime,shock] of Object.entries(baseShocks)){
      const policySet=regime==='normal'?preset:preset.filter(x=>dos.sensitivity_policies.includes(x.name))
      for await(const s of scenarios('test')){
        for(const policy of policySet)for(const seed of (regime==='normal'?testSeeds:testSeeds.slice(0,3))){
          sink.write(row(s,regime,policy,31,seed,run(s,seed,p,policy,31,shock)))
        }
      }
      console.log('test',regime)
    }
  }
  sink.end()
}else throw Error('Unknown mode '+mode)
