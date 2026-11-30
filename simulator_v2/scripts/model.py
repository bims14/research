"""Contextual ratios and empirical kernels, with explicit denominators."""
from collections import defaultdict
from bisect import bisect_left,bisect_right
from math import exp
import math

def key(*xs): return '|'.join(map(str,xs))
def band(t): return int(t//14400)%6
def dist_bin(m): return bisect_right((400,1000,2000,4000,8000,15000),m)
def age_bin(a): return bisect_right((15,35,65,120,240,480,900,1800),max(0,a))
def pickup_bin(m):return bisect_right((500,1500,3500),m)
def demand(groups,z,t):
    t=t//900*900-900
    for j in range(4):
        v=groups.get((z,t-900*j))
        if v is not None:return 0 if v<.4 else 1 if v<1 else 2
    return -1
def quantile(rs,p):
    return rs[min(len(rs)-1,int((len(rs)-1)*p))]
def conditional(keys,stats,k=30):
    total=stats.get('*',(0,0))
    p=total[1]/total[0] if total[0] else 0.
    for tag in keys:
        n,y=stats.get(tag,(0,0))
        p=(y+k*p)/(n+k)
    return p
class Totals(defaultdict):
    def __init__(self):super().__init__(lambda:[0.,0.])
    def add(self,keys,y,w=1):
        for k in ('*',*keys):
            self[k][0]+=w;self[k][1]+=y*w
class Samples(defaultdict):
    def __init__(self,rng,cap=300):
        super().__init__(list);self.rng=rng;self.cap=cap;self.n=defaultdict(int)
    def add(self,k,x):
        self.n[k]+=1
        vs=self[k]
        if len(vs)<self.cap: vs.append(x)
        else:
            j=self.rng.randrange(self.n[k])
            if j<self.cap:vs[j]=x

def exp_keys(sticky,d,a,t,m,z):
    b=dist_bin(d);a=age_bin(a);h=band(t)
    return (key(sticky),key(sticky,b),key(sticky,b,a),key(sticky,b,a,h,m),key(sticky,b,a,h,m,z))
def feed_exp_keys(sticky, geometry, age, t, market, zone):
    distance, radius, nearby, origin = geometry
    a=age_bin(age)
    return (key(sticky), key(sticky,distance,radius,nearby),
            key(sticky,distance,radius,nearby,a), key(sticky,distance,radius,nearby,a,band(t),market),
            key(sticky,distance,radius,nearby,a,band(t),market,zone),
            key(sticky,distance,radius,nearby,a,band(t),market,zone,origin))

def feed_size_keys(zone, radius, t, market):
    hour=band(t)
    radius_group=dist_bin(radius)
    return (key(zone,hour,market,radius_group),key(hour,market,radius_group),
            key(hour,radius_group),key(radius_group),'*')


class FeedSize:
    def __init__(self,histograms):
        self.distributions={}
        for context,histogram in histograms.items():
            values=[];cumulative=[];total=0
            for size,count in sorted((int(k),v) for k,v in histogram.items()):
                total+=count
                values.append(size);cumulative.append(total)
            if total:
                self.distributions[context]=(values,cumulative,total)

    def draw(self,zone,radius,t,market,u):
        for context in feed_size_keys(zone,radius,t,market):
            distribution=self.distributions.get(context)
            if distribution:
                values,cumulative,total=distribution
                return values[bisect_right(cumulative,u*total)]
        raise ValueError('No empirical feed-size distribution')


class FeedReach:
    """Training pickup support and the joint exposure model's geometry features."""
    def __init__(self, data):
        self.pairs=data['pairs']
        self.cache={}

    def zones(self,index,zone,radius):
        cache_key=(zone,radius)
        if cache_key not in self.cache:
            zones=[]
            for distance,origin in index.zones.get(zone,()):
                support=self.pairs.get(key(zone,origin))
                if distance>radius and (support is None or support[0]>radius):
                    continue
                if support is None:
                    minimum,values,n=distance,(),0
                else:
                    minimum,values=support
                    n=bisect_right(values,radius)
                # This is the empirical share among shown orders, a feature
                # rather than a second multiplicative probability of exposure.
                nearby=bisect_right((0,.1,.5,.9),n/len(values)) if values else -1
                geometry=(dist_bin(distance),dist_bin(radius),nearby,origin)
                fallback=minimum if minimum<=radius else distance
                zones.append((geometry,(fallback,values,n)))
            if len(self.cache)>=4096:self.cache.clear()
            self.cache[cache_key]=zones
        return self.cache[cache_key]

    def candidates(self,index,zone,t,radius,lookback,alive):
        if radius<=0:return
        for geometry,pickups in self.zones(index,zone,radius):
            origin=geometry[-1]
            ts=index.days.get(origin)
            if not ts:continue
            orders=index.by_zone[origin]
            for i in range(bisect_left(ts,t-lookback),bisect_right(ts,t)):
                order=orders[i]
                if alive(order,t):yield order,geometry,pickups

    def next_arrival(self,index,zone,radius,after,before):
        next_time=before
        for geometry,_ in self.zones(index,zone,radius):
            times=index.days.get(geometry[-1],())
            i=bisect_right(times,after)
            if i<len(times):
                next_time=min(next_time,times[i])
        return next_time

    @staticmethod
    def pickup(pickups,u):
        fallback,values,n=pickups
        if n:return values[int(u*n)]
        return fallback

def action_keys(z,t,m,n):
    size=bisect_right((4,9,15),n)
    return (key(size),key(size,band(t)),key(size,band(t),m),key(size,band(t),m,z))
def notice_keys(z,t,m): return (key(band(t)),key(band(t),m),key(band(t),m,z))
def notice_state_keys(state,z,t,m):
    return (state,key(state,band(t)),key(state,band(t),m),key(state,band(t),m,z))

def notice_context(state,wave,pickup,t):
    return (state,key(state,wave),key(state,wave,pickup_bin(pickup),band(t)))

def premium_bin(p,b):return bisect_right((-.001,.001,.1,.25,.4),b/max(1,p)-1)
def auction_keys(o,source,t,pick,bid,m):
    dp=pickup_bin(pick);a=age_bin(t-o[1]);pr=premium_bin(o[4],bid);price=bisect_right((180,300,500),o[4])
    return (source,key(source,pr),key(source,pr,dp),key(source,pr,dp,a),key(source,pr,dp,a,price,m,band(t)))
def features(c,t):
    o,d=c
    return (d/1000,math.log(max(1,o[4])/250),math.log(max(1,o[5])/600),math.log1p(max(0,t-o[1])/30))

def train_choice(cases):
    """Fit the same regularized multinomial logit for both snapshot resolutions."""
    beta = [0.] * 4
    for _ in range(42):
        gradient = [0.] * 4
        for alternatives, chosen in cases:
            scores = [sum(x * y for x, y in zip(values, beta)) for values in alternatives]
            top = max(scores)
            weights = [math.exp(score - top) for score in scores]
            total = sum(weights)
            for k in range(4):
                expected = sum(values[k] * weight for values, weight in zip(alternatives, weights)) / total
                gradient[k] += alternatives[chosen][k] - expected
        for k in range(4):
            beta[k] += .14 * (gradient[k] / max(1, len(cases)) - .003 * beta[k])
    return beta

# Order tuple: id, created, origin, destination, ask, ride_s, ride_m, recommended, known_cancel, known_win.
class MarketIndex:
    def __init__(self,c,start,end,lookback):
        self.orders=[tuple(r) for r in c.execute('''
          SELECT order_id,created_ts,from_zone,to_zone,passenger_price,trip_duration_s,trip_distance_m,
           recommended_price,cancel_ts,first_win
          FROM orders LEFT JOIN closes USING(order_id) WHERE created_ts BETWEEN ? AND ? ORDER BY created_ts,order_id
        ''',(start-lookback,end))]
        self.by_zone=defaultdict(list); self.ids={}
        for o in self.orders:
            self.by_zone[o[2]].append(o); self.ids[o[0]]=o
        self.days={z:[o[1] for o in os] for z,os in self.by_zone.items()}
        self.market={(r[0],r[1]):r[2]/(1+r[3]) for r in c.execute(
           'SELECT zone,slot_start,orders,drivers_in_feed FROM zone_demand WHERE slot_start BETWEEN ? AND ?',(start-3600,end))}
        self.dist={(r[0],r[1]):int(round(r[2]*1000)) for r in c.execute('SELECT * FROM zone_distances')}
        self.zones=defaultdict(list)
        for (a,b),m in self.dist.items(): self.zones[a].append((m,b))
        for zs in self.zones.values():zs.sort()
    def active(self,z,t,r,lookback,alive):
        for d,o in self.zones.get(z,()):
            if d>r:break
            ts=self.days.get(o)
            if not ts:continue
            ls=self.by_zone[o]
            for i in range(bisect_left(ts,t-lookback),bisect_right(ts,t)):
                order=ls[i]
                if alive(order,t):yield order,max(0,d)
