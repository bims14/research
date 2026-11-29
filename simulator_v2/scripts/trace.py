"""Export a shift trace and the comparable subset of legacy Lab metrics."""
import argparse,json
from common import WORK,DAY,db
from engine import Simulation,MarketIndex,Fitted,unit
p=argparse.ArgumentParser()
p.add_argument('shift',type=int);p.add_argument('--seed',default=109,type=int)
a=p.parse_args();c=db()
sh=c.execute('SELECT * FROM shifts WHERE shift_id=?',(a.shift,)).fetchone()
first=c.execute('SELECT t,zone,radius FROM feed WHERE shift_id=? ORDER BY t,rowid LIMIT 1',(a.shift,)).fetchone()
if first is None or sh is None:p.error('shift is outside the materialized cohort')
m=json.loads((WORK/'calibrated.json').read_text())
start,end=sh['shift_start'],sh['shift_end']
idx=MarketIndex(c,start//DAY*DAY,end,m['lookback'])
sim=Simulation(idx,Fitted(m),dict(sh),tuple(first),int(unit(a.seed,a.shift)*2**50),trace=True)
r=sim.run()
events=[(t-start,*x) for t,*x in sim.events]
for o in idx.orders:
    if start<=o[1]<=end:events.append((o[1]-start,'market_arrival',o[0]))
    t,k=sim.market.closure(o)
    if start<=t<=end and o[0] not in sim.market.reserved:events.append((t-start,'background_'+k,o[0]))
events.sort(key=lambda x:x[0])
print(json.dumps(dict(shift=a.shift,seed=a.seed,metrics=r,labMetricSubset=dict(gross=r['gross'],emptyKm=r['pickup'],
    pickupSeconds=r['pickup_s'],tripSeconds=r['trip_s'],completed=r['rides'],notifications=r['notices'],
    lost=r['lost'],bids=r['bids']),events=events),ensure_ascii=False))
