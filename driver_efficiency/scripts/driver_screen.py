"""Descriptive market-adjusted driver screen and H2 robustness."""
from collections import defaultdict
from math import log
from common import WORK,db,write_csv,write_json
from stats import infer,quant,paired

c=db()
q="""SELECT m.*, (SELECT 1.0*d.orders/(1+d.drivers_in_feed) FROM zone_demand d
 WHERE d.zone=m.first_zone AND d.slot_start BETWEEN (m.shift_start/900)*900-3600 AND (m.shift_start/900)*900-900
 ORDER BY d.slot_start DESC LIMIT 1) AS pressure
FROM shift_metrics m WHERE hours>=.5"""
all_rows=list(c.execute(q))
def cell(x):
    z=x['first_zone'] or '?'
    p=x['pressure']
    pressure=-1 if p is None else 0 if p<.4 else 1 if p<1 else 2
    return (x['hour']//4,int(x['day']%7>=5),min(4,int(x['hours'])),pressure,z)
levels=[defaultdict(lambda:[0.,0.]) for _ in range(3)]
for x in all_rows:
    if x['day']>=14: continue
    s=cell(x)
    for table,k in zip(levels,(s[:3],s[:4],s)):
        m=table[k]
        m[0]+=x['hours'];m[1]+=x['gross']
estimate=lambda stat,prior:(stat[1]+20*prior)/(stat[0]+20)
grand=sum(v[1] for v in levels[0].values())/sum(v[0] for v in levels[0].values())
pg=defaultdict(lambda:[0.]*8)
for x in all_rows:
    if x['day']<17: continue
    s=cell(x)
    om=grand
    for table,k in zip(levels,(s[:3],s[:4],s)):
        om=estimate(table[k],om)
    w=pg[x['driver_id']]
    for i,v in enumerate((1,x['hours'],x['gross'],om*x['hours'],x['bids'],x['pickup_km'],
                          x['notifications'],x['completed_rides'])):
        w[i]+=v
rows=[]
for d,(n,h,g,expected,b,p,k,rides) in pg.items():
    if n<5 or h<8:continue
    rows.append(dict(driver_id=d,n_shifts=int(n),hours=h,gross=g,gross_per_hour=g/h,expected_per_hour=expected/h,
                    adjusted_gross_per_hour=(g-expected)/h,adjusted_shrunk=(g-expected)/(h+8),
                    bids_per_1000=1000*b/g if g else None,pickup_km_per_1000=1000*p/g if g else None,
                    notices_per_1000=1000*k/g if g else None,rides_h=rides/h))
rows.sort(key=lambda row:row['adjusted_shrunk'],reverse=True)
write_csv('driver_efficiency_screen.csv',rows)

# Positive shifts only: exact within-group log-log slope around unit elasticity.
sets=defaultdict(list)
for x in all_rows:
    if x['day']<17 or not x['gross'] or not x['bids']: continue
    k=(x['driver_id'],x['hour']//6,int(x['day']%7>=5),min(6,int(x['hours'])))
    sets[k].append((log(x['bids']),log(x['gross'])))
xx=xy=0.
by=defaultdict(list)
for (d,*_),rs in sets.items():
    if len(rs)<2: continue
    mx=sum(x for x,y in rs)/len(rs);my=sum(y for x,y in rs)/len(rs)
    for x,y in rs:
        x-=mx;y-=my
        xx+=x*x;xy+=x*y;by[d].append((x,y))
beta=xy/xx
effect=infer(beta-1,[sum(x*(y-beta*x) for x,y in r)/xx for r in by.values()],
    sum(map(len,by.values())),len(by),elasticity=beta)
price_thr=310
median_lower=quant(x[0] for x in c.execute('SELECT cycle_gross_hour FROM ride_choice WHERE day<14 AND passenger_price<? AND cycle_gross_hour BETWEEN .01 AND 10000',(price_thr,)))['p50']
high=list(c.execute('SELECT driver_id,cycle_gross_hour FROM ride_choice WHERE day>=17 AND passenger_price>=? AND cycle_gross_hour BETWEEN .01 AND 10000',(price_thr,)))
share=paired((i,float(v<median_lower)) for i,v in high)
write_json('driver_screen.json',dict(top=rows[:3],bottom=rows[-3:],n=len(rows),H2_positive=effect,
   high_price_below_lower_median=share,train_lower_price_median=median_lower),WORK)
print('adjusted screen',len(rows),'positive elasticity',effect,flush=True)
