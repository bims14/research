"""Fit feed reach and exposure from training snapshots, preserving other fitted mechanisms."""
import random
from collections import Counter
from common import *
from model import *

c=db()
path=WORK/'fitted.json'
model=json.loads(path.read_text())
lookback=model['lookback']

def snapshots():
    last_shift=None
    last_t=0
    for sid,t,z,r,ids,p in c.execute('''
        SELECT f.shift_id,t,zone,radius,ids,pickups FROM feed f
        JOIN shifts s ON s.shift_id=f.shift_id
        WHERE s.shift_end<=? AND t BETWEEN s.shift_start AND s.shift_end
        ORDER BY f.shift_id,t,f.rowid
    ''',(TRAIN,)):
        if sid==last_shift and t-last_t<15:continue
        last_shift,last_t=sid,t
        yield sid,t,z,r,dict(zip(map(int,ids.split(';')),map(int,p.split(';')))) if ids and p else {}

orders=dict(c.execute('SELECT order_id,from_zone FROM orders WHERE created_ts<?',(TRAIN,)))
matrix={(a,b) for a,b in c.execute('SELECT zone_a,zone_b FROM zone_distances')}
reservoir=Samples(random.Random(82217))
minimum={}
for _,_,z,r,xs in snapshots():
    if r<=0:continue
    for oid,d in xs.items():
        origin=orders.get(oid)
        if not 0<=d<=r or (z,origin) not in matrix:continue
        k=key(z,origin)
        minimum[k]=min(d,minimum.get(k,d))
        reservoir.add(k,d)
reach_data={'pairs':{k:[minimum[k],sorted(v)] for k,v in reservoir.items()}}
del orders,matrix,reservoir
reach=FeedReach(reach_data)
stats=Totals()
counts=Counter()
rng=random.Random(16782)
index=MarketIndex(c,0,TRAIN-1,lookback)
last_sid=None
before=set()
frame=0
for sid,t,z,r,xs in snapshots():
    if sid!=last_sid:
        last_sid=sid
        before=set()
        frame=0
    if frame%4==0 and r>0 and z in index.zones:
        m=demand(index.market,z,t)
        pool=reach.candidates(index,z,t,r,lookback,lambda o,t: all(x is None or x>=t for x in o[8:10]))
        pos=[]
        neg=[]
        for o,geometry,_ in pool:
            (pos if o[0] in xs else neg).append((o,geometry))
        counts['positive_total_panels']+=len(xs)
        counts['positive_in_risk']+=len(pos)
        counts['negative_risk']+=len(neg)
        selected=rng.sample(neg,min(len(neg),50))
        counts['negative_sampled']+=len(selected)
        for sample,label,weight in ((pos,1,1),(selected,0,len(neg)/max(1,len(selected)))):
            for o,geometry in sample:
                keys=feed_exp_keys(int(o[0] in before),geometry,t-o[1],t,m,z)
                stats.add(keys,label,weight)
    before=set(xs)
    frame+=1
model['stats']['feed_exposure']=dict(stats)
model['feed_reach']=reach_data
model['counts'].update(counts)
dump(path,model)
print('Fitted feed reach',len(minimum),'zone pairs and new exposure',counts,flush=True)
