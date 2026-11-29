// Finite-horizon numerical reservation and semi-Markov value functions.
export const DELTA = 60
const HOURS = 4 * 3600
const epoch = (s, step) => Math.max(step, Math.ceil(s / step) * step)
const gridSteps = (s) => Math.max(1, Math.ceil(s / DELTA))
const get = (grid, z, h) => h > 0 ? grid[z]?.[h] ?? 0 : 0

export function offeredRate(offer, duration) {
  return 3600 * offer.price / Math.max(60, duration.pickup + duration.ride + 5)
}

export function statePayoff(offer, cfg, kind) {
  const penalty = cfg.penalty
  const revenue = offer.price * (1 - (cfg.commission ?? 0))
  // The dualized constraint concerns gross turnover; estimated expenses are
  // used only by the unconstrained economic policies.
  const net = penalty ? offer.price : revenue - (cfg.costKm ?? 0) * (offer.pickup + offer.distance)
  const drive = offer.serv.pickup + offer.serv.ride
  const completeTime = drive + (cfg.reentry ?? 0) + offer.serv.response
  const successPenalty = (penalty?.metric === 'drive' ? penalty.lambda * drive / 60 : 0)
    + (penalty?.metric === 'pickup' ? penalty.lambda * offer.pickup : 0)
  const line = (cfg.fixedPerHour ?? 0) / 3600 + (penalty?.metric === 'line' ? penalty.lambda / 60 : 0)
  return {
    successReward: (kind === 'reserve' ? net - (cfg.opportunityPerHour ?? 320)*drive/3600 : net) - successPenalty - line * completeTime,
    failReward: -line * offer.serv.fail,
    abortReward: -line * offer.serv.abort,
    stake: penalty?.metric === 'bids' ? penalty.lambda : 0,
    line,
    successTime: completeTime, failTime: offer.serv.fail, abortTime: offer.serv.abort,
    drive, completedElapsed: drive + offer.serv.response,
  }
}

function distributionIncrement(advantages, intensity) {
  if (!advantages.length || intensity <= 0) return 0
  const a=advantages.slice().sort((x,y)=>x-y)
  let prev=0, result=0
  for (let i=0; i<a.length; i++) {
    const v=Math.max(0,a[i])
    result+=(v-prev)*(-Math.expm1(-intensity*(a.length-i)/a.length))
    prev=v
  }
  return result
}

function bidValue(grid,z,h,x,config,kind) {
  const d=x.pay
  const p=x.p.win, q=x.p.complete
  // End-of-shift feasibility is checked before committing a bid from either
  // dynamic policy. Simple comparator rules intentionally do not use this.
  if (d.completedElapsed>h*DELTA) return -Infinity
  const clock=config.step??DELTA
  const nextSuccess=epoch(d.successTime,clock)
  const nextFail=epoch(d.failTime,clock)
  const nextAbort=epoch(d.abortTime,clock)
  const capped=(s)=>Math.min(s,h*DELTA)
  const fail=-d.line*capped(nextFail)
  const abort=-d.line*capped(nextAbort)
  if (kind==='reserve') {
    // The single-award stopping model terminates after one committed attempt.
    return p*q*d.successReward + p*(1-q)*d.abortReward + (1-p)*d.failReward - d.stake
  }
  const s=d.successReward-d.line*(capped(nextSuccess)-d.successTime)+get(grid,x.offer.to,h-gridSteps(nextSuccess))
  return p*q*s +
    p*(1-q)*(abort+get(grid,z,h-gridSteps(nextAbort))) +
    (1-p)*(fail+get(grid,z,h-gridSteps(nextFail))) - d.stake
}

export function makePlanner(kernels, zones, enrich) {
  const cache=new Map(), prepared=new Map()
  function context(z, band, market) {
    return kernels[z+'|'+band+'|'+market] ?? kernels[z+'|'+band+'|-1']
  }
  function table(cfg, band, market, kind) {
    const name=JSON.stringify([cfg.signature,band,market,kind])
    if(cache.has(name)){
      const result=cache.get(name)
      cache.delete(name); cache.set(name,result)
      return result
    }
    const contextKey=JSON.stringify([cfg.winScale,cfg.duration,cfg.serviceScale,cfg.waitScale,band,market])
    if(!prepared.has(contextKey)){
      const m={}
      for(const z of zones) {
        const k=context(z,band,market)
        if(!k) continue
        const offers=k.marks.slice(0,16).map(r=>enrich(r,z,band,market,cfg))
        const qualified=offers.filter(o=>o.pickup<=1.5 && offeredRate(o,o.serv)>=600).length
        // Match empirical 60-second survival approximately, using mark mix to
        // convert the suitable-offer hazard to a total opportunity intensity.
        const frac=(qualified+2)/(offers.length+8)
        const fromSurvival=-Math.log(Math.max(.02,1-k.probability_good_60))/frac
        const clustered=60*k.lambda_epoch
        const intensity=Math.max(.02,Math.min(8,Math.sqrt(Math.max(.01,fromSurvival)*Math.max(.02,clustered))))
        m[z]={offers,intensity}
      }
      if(prepared.size>80)prepared.delete(prepared.keys().next().value)
      prepared.set(contextKey,m)
    }
    const grid={}
    const H=HOURS/DELTA
    const marks={}
    const m=prepared.get(contextKey)
    for(const z of zones){
      grid[z]=new Float64Array(H+1)
      if(m[z]) marks[z]=m[z].offers.map(offer=>({offer,p:offer.p,pay:statePayoff(offer,cfg,kind)}))
    }
    const penalty=cfg.penalty
    const linePerSec=(cfg.fixedPerHour??0)/3600+(penalty?.metric==='line'?penalty.lambda/60:0)
    const wait=cfg.step??DELTA
    const waitSteps=gridSteps(wait)
    const visibleSeconds=Math.min(wait,Math.max(30,180/(cfg.competition??1)))
    const temp=[]
    for(let h=1;h<=H;h++){
      for(const z of zones) {
        const waiting=get(grid,z,h-waitSteps)-linePerSec*Math.min(wait,h*DELTA)
        const floor=Math.max(0,waiting)
        temp.length=0
        for(const x of marks[z] ?? []){
          const delta=bidValue(grid,z,h,x,cfg,kind)-floor
          temp.push(Math.max(0,delta))
        }
        const intensity=(m[z]?.intensity ?? .1)*(visibleSeconds/DELTA)*(cfg.intensity ?? 1)/(cfg.waitScale ?? 1)
        grid[z][h]=floor+distributionIncrement(temp,intensity)
      }
    }
    if(cache.size>100) cache.delete(cache.keys().next().value)
    cache.set(name,grid)
    return grid
  }
  function choose(offers,z,remaining,band,market,cfg,kind) {
    const grid=table(cfg,band,market,kind)
    const h=Math.max(0,Math.min(HOURS/DELTA,Math.floor(remaining/DELTA)))
    if(!h) return {candidate:null,stop:cfg.penalty?.metric==='line'}
    const line=(cfg.fixedPerHour??0)/3600+(cfg.penalty?.metric==='line'?cfg.penalty.lambda/60:0)
    const wait=cfg.step??DELTA
    const continuation=get(grid,z,h-gridSteps(wait))-line*Math.min(wait,h*DELTA)
    const value=grid[z]?.[h]??0
    let best=null, q=Math.max(0,continuation)
    for(const offer of offers) {
      const v=bidValue(grid,z,h,{offer,p:offer.p,pay:statePayoff(offer,cfg,kind)},cfg,kind)
      if(v>q) {q=v;best=offer}
    }
    return {candidate:best,stop:!best && cfg.penalty?.metric==='line' && value<1e-7,waitValue:continuation}
  }
  const thresholds=new Map()
  function rateThreshold(z,band,market,cfg) {
    const key=[z,band,market,cfg.duration,cfg.serviceScale].join("|")
    if(thresholds.has(key))return thresholds.get(key)
    const m=context(z,band,market)
    if(!m?.marks.length) return 650
    const arr=m.marks.map(o=>enrich(o,z,band,market,cfg))
      .filter(x=>x.pickup<=3).map(x=>offeredRate(x,x.serv)).sort((a,b)=>a-b)
    if(!arr.length) return 650
    const rate=arr[Math.floor((arr.length-1)*.55)]
    thresholds.set(key,rate)
    return rate
  }
  return {choose,rateThreshold}
}

export function numericalChecks() {
  const first=distributionIncrement([100],Math.log(2))
  const second=distributionIncrement([25,100],2)
  const half=distributionIncrement([0,100],Math.log(4))
  if(Math.abs(first-50)>1e-10 || Math.abs(half-50)>1e-10 || second<first || distributionIncrement([],1)!==0)
    throw Error('Maximum of compound Poisson marks is inconsistent')
  const fixture={p:{win:.5,complete:1},offer:{to:'A'},pay:{
    successTime:60,failTime:60,abortTime:60,completedElapsed:60,successReward:100,failReward:0,abortReward:0,line:0,stake:0,
  }}
  const q=bidValue({A:[0,20,30]},'A',2,fixture,{},'smdp')
  if(q!==70) throw Error('Semi-Markov continuation fixture mismatch')
  return {one_mark_expected:50,semi_markov_q:70}
}
