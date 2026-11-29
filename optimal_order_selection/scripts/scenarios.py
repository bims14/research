"""Build independent historical replay inputs by streaming a time-ordered market."""
import datetime as dt
from collections import defaultdict
import json
import random
import sys
from common import DAY, TRAIN, VALID, END, WORK, connect, dump

c=connect()
rng=random.Random(41727)
groups=defaultdict(list)
for r in c.execute("""SELECT * FROM shift_metrics WHERE day BETWEEN 14 AND 20
 AND hours BETWEEN .75 AND 4 AND first_zone IS NOT NULL
 AND first_feed BETWEEN shift_start AND shift_start+300 AND shift_end<=?
 ORDER BY day,shift_id""",(END,)):
    if not str(r['first_zone']).isdigit() or r['radius_m']<=0: continue
    groups[('validation' if r['day']<17 else 'test',r['day'],r['hour']//4)].append(dict(r))

sample=[]
for split,per in [('validation',2),('test',5)]:
    drivers=set()
    for (part,day,band),pool in sorted(groups.items()):
        if part!=split:continue
        rng.shuffle(pool)
        chosen=0
        for row in pool:
            if row['driver_id'] in drivers:continue
            drivers.add(row['driver_id'])
            row['split']=split
            sample.append(row)
            chosen+=1
            if chosen==per:break
sample.sort(key=lambda r:r['shift_start'])
dist={f'{a}:{b}':d for a,b,d in c.execute('SELECT * FROM zone_distances')}
zones=sorted({k.split(':')[0] for k in dist})
accepts=defaultdict(list)
for o,d,t,b in c.execute('SELECT order_id,driver_id,accept_ts,bid_ts FROM bid_features WHERE bid_ts>=? AND bid_ts<? AND win=1 ORDER BY accept_ts',(TRAIN-7200,END)):
    hist=accepts[o]
    if len(hist)<5 and all(x[0]!=d for x in hist):hist.append((d,t,b))
dem=list(c.execute('SELECT slot_start,zone,orders,drivers_in_feed FROM zone_demand WHERE slot_start>=? ORDER BY slot_start',(TRAIN-7200,)))
market=c.execute('SELECT * FROM orders WHERE created_ts BETWEEN ? AND ? ORDER BY created_ts,order_id',(TRAIN-1800,END))
current=next(market,None)
pending=[]
base=dt.datetime(2025,12,1)
def ts(x):return (base+dt.timedelta(seconds=x)).isoformat(sep=' ')
print('Selected shifts', {f:sum(x['split']==f for x in sample) for f in ('validation','test')},flush=True)
with (WORK/'scenarios.ndjson').open('w') as file:
    for x in sample:
        start,end=x['shift_start'],x['shift_end']
        sid,driver=x['shift_id'],x['driver_id']
        pending=[r for r in pending if r['created_ts']>=start-1800]
        while current and current['created_ts']<=end:
            if current['created_ts']>=start-1800:pending.append(current)
            current=next(market,None)
        os={}
        for r in pending:
            t=r['created_ts']
            if t>end:break
            if r['from_zone'] not in zones or r['to_zone'] not in zones:continue
            oid=r['order_id']
            z=dict(id=str(oid),at=t-start,from_=r['from_zone'],to=r['to_zone'],
                   distance=r['trip_distance_m']/1000,duration=r['trip_duration_s'],price=r['passenger_price'])
            z['from']=z.pop('from_')
            if r['cancel_ts'] is not None:z['cancelAt']=r['cancel_ts']-start
            other=next((a-start for d,a,b in accepts.get(oid,[]) if d!=driver and b<=end),None)
            if other is not None:z['competitorAt']=other
            os[str(oid)]=z
        bids=[]
        for b in c.execute('SELECT * FROM bid_features WHERE shift_id=? ORDER BY bid_ts,bid_id',(sid,)):
            if str(b['order_id']) not in os:continue
            o=dict(orderId=str(b['order_id']),at=b['bid_ts']-start,pickupKm=b['pickup_m']/1000,
                   pickupSeconds=b['pickup_s'],price=b['bid_price'],outcome=b['outcome'],source=b['source'])
            if b['accept_ts'] is not None:o['acceptAt']=b['accept_ts']-start
            if b['done_ts'] is not None:o['doneAt']=b['done_ts']-start
            bids.append(o)
        scenario=dict(shift=dict(id=str(sid),driver=str(driver),start=ts(start),end=ts(end),rides=x['rides'],earnings=x['earnings']),
            duration=end-start,epoch=start,initialZone=str(x['first_zone']),initialZoneAt=x['first_feed']-start,
            radius=x['radius_m']/1000,orders=list(os.values()),bids=bids,snapshots=[],sources=[],excludedZones=0,
            demand=[dict(at=t-start,zone=str(z),orders=num,drivers=ds) for t,z,num,ds in dem if start-7200<=t<=end],
            study=dict(split=x['split'],day=x['day'],gross=x['gross'],completed=x['completed_rides'],
                       pickup=x['pickup_km'],attempts=x['bids'],drive=x['occupied_s_union'],
                       known_competitor=sum('competitorAt' in z for z in os.values())/max(1,len(os))))
        file.write(json.dumps(scenario,separators=(',',':'))+'\n')
dump('geography.json',dict(distances=dist,zones=zones),WORK)
dump('scenario_sample.json',{'seed':41727,'shifts':[{k:x[k] for k in ('split','day','shift_id','driver_id','hours','gross','completed_rides','pickup_km','bids')} for x in sample]})
print('Scenarios ready',len(sample),flush=True)
