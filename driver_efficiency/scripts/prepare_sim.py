"""Prepare stratified historical market scenarios for the existing TS engine."""
import random
from collections import defaultdict
from common import WORK, db, stamp, write_json

c=db()
d={f'{a}:{b}':v for a,b,v in c.execute('SELECT * FROM zone_distances')}
zs=sorted({a.split(':')[0] for a in d})
rng=random.Random(247)
candidates=defaultdict(list)
for r in c.execute("""SELECT * FROM shift_metrics
 WHERE day BETWEEN 14 AND 20 AND hours BETWEEN .75 AND 3 AND first_zone IS NOT NULL
 AND first_feed BETWEEN shift_start AND shift_start+300
 AND shift_end<21*86400 ORDER BY day,shift_id"""):
    if r['first_zone'] in zs:
        candidates[('test' if r['day']>=17 else 'validation',r['day'],r['hour']//6)].append(r)
sample=[]
for split,n in [('validation',1),('test',2)]:
    used=set()
    for (part,day,h),rows in sorted(candidates.items()):
        if part!=split: continue
        rng.shuffle(rows)
        picked=0
        for row in rows:
            if row['driver_id'] in used: continue
            used.add(row['driver_id'])
            sample.append((part,row))
            picked+=1
            if picked>=n: break
print('eligible',sum(map(len,candidates.values())), 'sample',len(sample),flush=True)

by_time={}
demand=[]
for r in c.execute('SELECT * FROM zone_demand WHERE slot_start>=13*86400 ORDER BY slot_start'):
    demand.append((r['slot_start'],r['zone'],r['orders'],r['drivers_in_feed']))
for split,x in sample:
    start,end=x['shift_start'],x['shift_end']
    capture=x['first_feed']
    driver=x['driver_id']
    shift=x['shift_id']
    om={}
    for rec in c.execute("""SELECT o.*,
         (SELECT min(accept_ts) FROM bid_features b WHERE b.order_id=o.order_id AND b.driver_id!=?
          AND b.bid_ts<=? AND b.win=1) AS competitor
         FROM orders o WHERE o.created_ts BETWEEN ? AND ? ORDER BY o.created_ts,o.order_id""",
         (driver,end,start-1800,end)):
        oid=str(rec['order_id'])
        o=dict(id=oid,at=rec['created_ts']-start,from_zone=rec['from_zone'],to=rec['to_zone'],
               distance=rec['trip_distance_m']/1000,duration=rec['trip_duration_s'],price=rec['passenger_price'])
        o['from']=o.pop('from_zone')
        if rec['cancel_ts'] is not None: o['cancelAt']=rec['cancel_ts']-start
        if rec['competitor'] is not None: o['competitorAt']=rec['competitor']-start
        om[oid]=o
    bids=[]
    for r in c.execute('SELECT * FROM bid_features WHERE shift_id=? AND driver_id=? ORDER BY bid_ts,bid_id',(shift,driver)):
        if str(r['order_id']) not in om: continue
        b=dict(orderId=str(r['order_id']),at=r['bid_ts']-start,pickupKm=r['pickup_m']/1000,
               pickupSeconds=r['pickup_s'],price=r['bid_price'],outcome=r['outcome'],source=r['source'])
        if r['accept_ts'] is not None: b['acceptAt']=r['accept_ts']-start
        if r['done_ts'] is not None: b['doneAt']=r['done_ts']-start
        bids.append(b)
    s=dict(shift=dict(id=str(shift),driver=str(driver),start=stamp(start),end=stamp(end),
               rides=x['rides'],earnings=x['earnings']),
           duration=end-start,initialZone=x['first_zone'],initialZoneAt=capture-start,
           radius=x['radius_m']/1000 if x['radius_m'] and x['radius_m']>0 else 15,
           orders=list(om.values()),bids=bids,snapshots=[dict(at=capture-start,zone=x['first_zone'],orders=[])],
           demand=[dict(at=t-start,zone=z,orders=o,drivers=r) for t,z,o,r in demand if start-3600<=t<=end],
           distances=d,zones=zs,excludedZones=sum(o['from'] not in zs or o['to'] not in zs for o in om.values()),sources=[],
           study=dict(split=split,day=x['day'],hour=x['hour'],history_gross=x['gross'],
                history_rides=x['completed_rides'],history_pickup=x['pickup_km'],
                capture=capture,market_competitor_coverage=sum('competitorAt' in o for o in om.values())/max(1,len(om))))
    by_time[str(shift)]=s
    print(split,shift,len(om),flush=True)
write_json('scenarios.json',by_time,WORK)
