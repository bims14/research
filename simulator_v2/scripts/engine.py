"""Headless event engine. Fitted parameters contain no test outcomes."""
from dataclasses import dataclass,field
from bisect import bisect_left,bisect_right
from collections import Counter
from heapq import heappop,heappush,nsmallest
import math
from model import *

MASK=(1<<64)-1
def unit(seed,*xs):
    x=seed&MASK
    for v in xs:
        x=(x^int(v))*0x9e3779b97f4a7c15&MASK
        x^=x>>31
    x=(x^(x>>30))*0xbf58476d1ce4e5b9&MASK
    x=(x^(x>>27))*0x94d049bb133111eb&MASK
    return ((x^(x>>31))>>11)*2**-53

def weighted(values,weights,u):
    total=sum(weights)
    if not total:return None
    u*=total
    for x,w in zip(values,weights):
        u-=w
        if u<0:return x
    return values[-1]

class Fitted:
    def __init__(self,d,k=45):
        self.data=d;self.k=k;self.cache={}
        self.feed_reach=FeedReach(d['feed_reach'])
        self.feed_size=FeedSize(d['feed_size'])
        self.feed_refresh={k:([r[1] for r in values],[r[0] for r in values])
                           for k,values in d['feed_refresh'].items()}
        self.life={k:([r[1] for r in a],a) for k,a in d['survival'].items()}
        self.notice_targets={}
        for w,rs in d['samples']['notice_pick'].items():
            counts=Counter(pickup_bin(x) for x in rs)
            self.notice_targets[w]=[counts[i]+1 for i in range(4)]
    def prob(self,g,ks):
        k=g,ks
        if k not in self.cache:
            if len(self.cache)>300000:self.cache.clear()
            self.cache[k]=conditional(ks,self.data['stats'][g],self.data.get('smoothing',{}).get(g,self.k))
        return self.cache[k]
    def draw(self,group,ks,u,fallback=None):
        d=self.data['samples'][group]
        for k in (*ks,'*'):
            values=d.get(str(k))
            if values:return values[min(len(values)-1,int(u*len(values)))]
        return fallback
    def refresh_delay(self,state,t,u):
        cdf,delays=self.feed_refresh.get(key(state,band(t)),self.feed_refresh[state])
        i=bisect_right(cdf,u)
        return delays[i] if i<len(delays) else math.inf
    def closing(self,o,u,v):
        cdf,a=self.life.get(str(band(o[1])),self.life['*'])
        j=bisect_left(cdf,u)
        return (o[1]+a[j][0], 'cancel' if v<a[j][2] else 'competitor') if j<len(a) else (math.inf,'censored')

class MarketEngine:
    def __init__(self,index,fit,seed):
        self.index=index;self.fit=fit;self.seed=seed
        self.closes={};self.reserved=set()
    def closure(self,o):
        oid=o[0]
        z=self.closes.get(oid)
        if z is None:
            z=self.fit.closing(o,unit(self.seed,oid,1),unit(self.seed,oid,2))
            self.closes[oid]=z
        return z
    def alive(self,o,t):
        return o[1]<=t and o[0] not in self.reserved and self.closure(o)[0]>t
    def take(self,o):
        self.reserved.add(o[0])

class ExposureEngine:
    def __init__(self,index,fit,market,seed):
        self.index=index;self.fit=fit;self.market=market;self.seed=seed
        self.before={}
    def pickup(self,o,d,z,t):
        return self.fit.draw('pickup_m',(key(z,o[2]),str(dist_bin(d))),unit(self.seed,o[0],int(z),3),d)
    def show(self,z,r,t):
        if not self.index.zones.get(z) or r<=0:
            self.before={}
            return {}
        m=demand(self.index.market,z,t)
        probabilities={}
        reach=self.fit.feed_reach
        size=self.fit.feed_size.draw(z,r,t,m,unit(self.seed,int(z),t,32))

        def ranked_candidates():
            for o,geometry,pickups in reach.candidates(self.index,z,t,r,self.fit.data['lookback'],self.market.alive):
                presence=int(o[0] in self.before)
                context=presence,geometry,age_bin(t-o[1])
                if context not in probabilities:
                    probabilities[context]=self.fit.prob('feed_exposure',feed_exp_keys(presence,geometry,t-o[1],t,m,z))
                weight=probabilities[context]
                if weight>0:
                    clock=-math.log1p(-unit(self.seed,o[0],t,7))/weight
                    yield clock,o[0],o,pickups

        upcoming={oid:(o,reach.pickup(pickups,unit(self.seed,oid,int(z),3)))
                  for _,oid,o,pickups in nsmallest(size,ranked_candidates())}
        self.before=upcoming
        return upcoming

@dataclass
class DriverStateEngine:
    zone:str
    radius:int
    phase:str='idle'
    tried:set=field(default_factory=set)
    next_allowed:int=0
    generation:int=0

class MatchingPolicy:
    def choose(self,offers,t,u):
        raise NotImplementedError

class HistoricalBehaviorPolicy(MatchingPolicy):
    def __init__(self,fit):self.fit=fit
    def choose(self,offers,t,u):
        if not offers:return None
        beta=self.fit.data['beta']
        weights=[sum(a*b for a,b in zip(beta,features(x,t))) for x in offers]
        top=max(weights)
        return weighted(offers,[math.exp(x-top) for x in weights],u)
    def bid_delay(self,z,t,m,size,u,*,round_seconds=True):
        if not size:return math.inf
        rate=self.fit.prob('action',action_keys(z,t,m,size))
        if rate<=0:return math.inf
        delay=-math.log(max(1e-12,1-u))/rate
        return math.ceil(delay) if round_seconds else delay

class AuctionEngine:
    def __init__(self,index,fit,market,seed):
        self.index=index;self.fit=fit;self.market=market;self.seed=seed
    def send(self,o,d,source,t,offered=None,wave=None):
        p=o[4]
        factor=self.fit.draw('premium',(key(source,band(t),pickup_bin(d)),key(source,band(t)),source),
             unit(self.seed,o[0],12),1)
        if offered is not None:
            markup=self.fit.draw('notice_markup',(str(wave),),unit(self.seed,o[0],31))
            if markup is not None:
                p=offered
                factor=markup
        price=max(1,round(p*factor))
        m=demand(self.index.market,o[2],t)
        k=auction_keys(o,source,t,d,price,m)
        won=unit(self.seed,o[0],13)<self.fit.prob('win',k)
        done=won and unit(self.seed,o[0],14)<self.fit.prob('complete',k)
        # Time of loss is absent. Use an empirical response latency proxy
        # without counting next-bid time as an additional blocking delay.
        lag=self.fit.draw('win_delay',(source,),unit(self.seed,o[0],15),0)
        if won:self.market.take(o)
        return won,done,price,max(0,lag)

class TripEngine:
    def __init__(self,fit,seed):self.fit=fit;self.seed=seed
    def durations(self,o,d):
        p=self.fit.draw('pickup_s',(str(pickup_bin(d)),),unit(self.seed,o[0],16),0)
        factor=self.fit.draw('ride_factor',(str(bisect_right((360,900,1200),o[5])),),unit(self.seed,o[0],17),1.)
        return max(1,p),max(1,round(o[5]*factor))
    def abort(self,o):
        return max(0,self.fit.draw('abort_block',(),unit(self.seed,o[0],18),0))

class MetricsEngine:
    def __init__(self,end):
        self.end=end;self.m=Counter();self.intertrip=[];self.last_done=None
    def frame(self,n):self.m.update(frames=1,feed_sum=n)
    def pickup(self,t,s,d):
        v=max(0,min(s,self.end-t))
        self.m['drive']+=v
        self.m['pickup_s']+=v
        self.m['pickup']+=d/1000*v/s
    def ride(self,t,s):
        v=max(0,min(s,self.end-t))
        self.m['drive']+=v;self.m['trip_s']+=v
    def complete(self,t,price):
        self.m.update(rides=1,gross=price); self.last_done=t
    def win(self,t):
        if self.last_done is not None and t>=self.last_done:self.intertrip.append(t-self.last_done)
    def result(self):
        r={k:self.m[k] for k in ('gross','rides','bids','pickup','drive','notices','notice_reactions','feed_bids','notice_bids','advance_notice_bids','lost','abort','frames','exposed_new','pickup_s','trip_s')}
        r.update(feed_size=self.m['feed_sum']/max(1,self.m['frames']),gap=sum(self.intertrip)/len(self.intertrip) if self.intertrip else None,
            gap_n=len(self.intertrip))
        return r

class Simulation:
    def __init__(self,index,fit,shift,initial,seed,policy=None,trace=False,*,include_refresh_boundary=False,
                 continuous_feed_clock=False):
        self.index=index;self.fit=fit;self.sh=shift;self.seed=seed;self.serial=0
        self.include_refresh_boundary=include_refresh_boundary
        self.continuous_feed_clock=continuous_feed_clock
        t,z,r=initial
        self.driver=DriverStateEngine(z,r)
        self.market=MarketEngine(index,fit,seed)
        self.exposure=ExposureEngine(index,fit,self.market,seed)
        self.auction=AuctionEngine(index,fit,self.market,seed)
        self.trip=TripEngine(fit,seed)
        self.policy=policy or HistoricalBehaviorPolicy(fit)
        self.behavior=HistoricalBehaviorPolicy(fit)
        self.metrics=MetricsEngine(shift['shift_end'])
        self.q=[];self.present={};self.notified=set();self.frame_end=t
        self.events=[] if trace else None
        self.feed_revision=0
        self.refresh_revision=0
        self.frame_started=None
        self.notice_revision=0
        self.advance_pending=False
        self.next_booking=None
        self.schedule_refresh(t)
        self.plan_notice(t,z)
    def push(self,t,kind,payload=None):
        if t<=self.sh['shift_end'] and math.isfinite(t):
            self.serial+=1
            # The destination is current at the instant a trip completes.
            priority=0 if kind=='done' else 2
            if self.include_refresh_boundary and kind=='feed_action' and t==self.frame_end:
                # The old frame accounts for the full final second of exposure.
                # current(t) still excludes orders that close at that timestamp.
                priority=1
            heappush(self.q,(t,(priority,self.serial),kind,payload))
    def plan_notice(self,t,z):
        self.notice_revision+=1
        m=demand(self.index.market,z,t)
        rate=self.fit.prob('notice_state_rate',notice_state_keys(self.driver.phase,z,t,m))
        if rate:
            dt=math.ceil(-math.log(max(1e-12,1-unit(self.seed,t,8,self.notice_revision)))/rate)
            self.push(t+max(1,dt),'notice',self.notice_revision)

    def refresh_state(self):
        return 'busy' if self.driver.phase in ('pickup','trip') else 'search'

    def schedule_refresh(self,at):
        self.frame_end=at
        self.refresh_revision+=1
        self.push(at,'refresh',self.refresh_revision)

    def plan_refresh(self,t):
        dt=self.fit.refresh_delay(self.refresh_state(),t,unit(self.seed,t,5))
        self.schedule_refresh(t+max(1,dt))

    def set_phase(self,phase,t,reschedule_feed=True):
        previous=self.refresh_state()
        self.driver.phase=phase
        self.plan_notice(t,self.driver.zone)
        if reschedule_feed and self.frame_started is not None and previous!=self.refresh_state():
            self.plan_refresh(t)

    def plan_feed(self,t):
        self.driver.generation+=1
        if self.driver.phase!='idle':return
        xs=self.current(t)
        z=self.driver.zone
        if not xs:
            # Subscribe to a market arrival instead of repeatedly drawing from
            # the same empty book while waiting for the periodic refresh.
            wake=self.fit.feed_reach.next_arrival(self.index,z,self.driver.radius,t,self.frame_end)
            if wake<self.frame_end:
                self.schedule_refresh(wake)
            return
        m=demand(self.index.market,z,t)
        dt=self.behavior.bid_delay(z,t,m,len(xs),unit(self.seed,t,9,self.driver.generation),
                                   round_seconds=not self.continuous_feed_clock)
        at=t+max(1e-6 if self.continuous_feed_clock else 1,dt)
        if at<self.frame_end or (self.include_refresh_boundary and at==self.frame_end):
            self.push(at,'feed_action',self.driver.generation)

    def current(self,t):
        return [x for oid,x in self.present.items() if oid not in self.driver.tried and self.market.alive(x[0],t)]
    def offer_notice(self,t):
        z=self.driver.zone
        self.plan_notice(t,z)
        state=self.driver.phase
        wave=self.fit.draw('notice_state_wave',(key(state,band(t)),state),unit(self.seed,t,10),1)
        buckets=[[] for _ in range(4)]
        for o,d in self.index.active(z,t,self.driver.radius,self.fit.data['lookback'],self.market.alive):
            if o[0] not in self.notified and o[0] not in self.driver.tried:
                # Group by inferred pickup, sample a wave-specific distance
                # stratum, then choose one eligible order in that stratum.
                # No arbitrary top-N truncation.
                buckets[pickup_bin(d)].append((o,d))
        k=weighted(list(range(4)),[w if buckets[i] else 0 for i,w in enumerate(self.fit.notice_targets.get(str(wave),[1]*4))],
            unit(self.seed,t,21))
        if k is None:return
        pool=buckets[k];o,d=pool[min(len(pool)-1,int(unit(self.seed,t,22)*len(pool)))]
        d=self.exposure.pickup(o,d,z,t)
        self.notified.add(o[0])
        self.metrics.m['notices']+=1
        p=self.fit.prob('notice_state_reaction',notice_context(state,wave,d,t))
        if unit(self.seed,o[0],23)<p:
            dt=self.fit.draw('notice_state_reaction_delay',(key(state,wave),),unit(self.seed,o[0],24),0)
            offered=max(1,round(o[4]*self.fit.draw('notice_price_factor',(str(wave),),unit(self.seed,o[0],30),1)))
            self.push(t+max(0,dt),'notice_reaction',(o,d,wave,offered))
    def bid(self,t,o,d,source,offered=None,wave=None):
        state=self.driver.phase
        advanced=(source=='smartnotif' and state=='trip' and not self.advance_pending and self.next_booking is None)
        if not self.market.alive(o,t) or o[0] in self.driver.tried or (state!='idle' and not advanced):
            return
        self.driver.tried.add(o[0])
        if advanced:
            self.advance_pending=True
        else:
            self.set_phase('pending',t)
            self.driver.generation+=1
        self.metrics.m.update({'bids':1,'notice_bids' if source=='smartnotif' else 'feed_bids':1})
        if self.events is not None:self.events.append((t,'bid',o[0],source))
        won,done,price,lag=self.auction.send(o,d,source,t,offered,wave)
        booking=(o,d,done,price)
        if advanced:
            self.metrics.m['advance_notice_bids']+=1
            self.push(t+lag,'advance_outcome',(won,booking))
        else:
            self.push(t+lag,'win' if won else 'loss',booking)

    def start_booking(self,t,booking,record_win=True):
        o,d,done,price=booking
        if record_win:self.metrics.win(t)
        self.set_phase('pickup',t)
        if not done:self.push(t+self.trip.abort(o),'abort')
        else:
            pickup,ride=self.trip.durations(o,d)
            self.metrics.pickup(t,pickup,d)
            self.push(t+pickup,'trip',(o,ride,price))

    def refresh_feed(self,t):
        self.feed_revision+=1
        self.frame_started=t
        previous=self.present
        self.present=self.exposure.show(self.driver.zone,self.driver.radius,t)
        self.metrics.frame(len(self.present))
        self.metrics.m['exposed_new']+=len(self.present.keys()-previous.keys())
        self.plan_refresh(t)
        for oid,(o,_) in self.present.items():
            closes,cause=self.market.closure(o)
            if t<closes<self.sh['shift_end']:
                self.push(closes,'market_close',(self.feed_revision,oid,cause))
        self.plan_feed(t)

    def run(self):
        while self.q:
            t,_,kind,x=heappop(self.q)
            if t>=self.sh['shift_end'] and kind!='done':continue
            if kind=='refresh' and x!=self.refresh_revision:continue
            if kind=='notice' and x!=self.notice_revision:continue
            if kind=='market_close' and x[0]!=self.feed_revision:continue
            if self.events is not None:self.events.append((t,kind))
            if kind=='refresh':
                self.refresh_feed(t)
            elif kind=='market_close':
                _,oid,cause=x
                if self.present.pop(oid,None) is not None:
                    self.exposure.before.pop(oid,None)
                    if self.events is not None:self.events.append((t,cause,oid))
                    self.plan_feed(t)
            elif kind=='notice':
                self.offer_notice(t)
            elif kind=='notice_reaction':
                o,d,wave,offered=x
                self.metrics.m['notice_reactions']+=1
                state=self.driver.phase
                p=self.fit.prob('notice_state_bid',notice_context(state,wave,d,t))
                if unit(self.seed,o[0],25)<p:
                    delay=self.fit.draw('notice_state_bid_delay',(state,),unit(self.seed,o[0],33),0)
                    if delay:self.push(t+delay,'notice_submit',x)
                    else:self.bid(t,o,d,'smartnotif',offered,wave)
            elif kind=='notice_submit':
                o,d,wave,offered=x
                self.bid(t,o,d,'smartnotif',offered,wave)
            elif kind=='feed_action':
                if x!=self.driver.generation or self.driver.phase!='idle':continue
                choice=self.policy.choose(self.current(t),t,unit(self.seed,t,11))
                if choice:self.bid(t,*choice,'feed')
            elif kind=='loss':
                self.metrics.m['lost']+=1
                self.set_phase('idle',t);self.plan_feed(t)
            elif kind=='win':
                self.start_booking(t,x)
            elif kind=='advance_outcome':
                won,booking=x
                self.advance_pending=False
                if won:
                    if self.driver.phase=='trip':self.next_booking=booking
                    else:self.start_booking(t,booking)
                else:
                    self.metrics.m['lost']+=1
                    if self.driver.phase=='pending':
                        self.set_phase('idle',t);self.plan_feed(t)
            elif kind=='abort':
                self.metrics.m['abort']+=1
                self.set_phase('idle',t);self.plan_feed(t)
            elif kind=='trip':
                o,dur,price=x
                self.set_phase('trip',t);self.metrics.ride(t,dur);self.push(t+dur,'done',(o,price))
            elif kind=='done':
                o,price=x
                self.metrics.complete(t,price)
                self.driver.zone=o[3]
                self.present={}
                self.exposure.before={}
                self.driver.generation+=1
                if t<self.sh['shift_end']:
                    if self.next_booking is not None:
                        booking,self.next_booking=self.next_booking,None
                        self.start_booking(t,booking,record_win=False)
                    elif self.advance_pending:
                        self.set_phase('pending',t,reschedule_feed=False)
                    else:
                        self.set_phase('idle',t,reschedule_feed=False)
                        if self.events is not None:self.events.append((t,'return_search'))
                    if self.events is not None:self.events.append((t,'refresh'))
                    self.refresh_feed(t)
        if self.events is not None:self.events.append((self.sh['shift_end'],'shift_end'))
        return self.metrics.result()
