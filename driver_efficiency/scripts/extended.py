"""Additional audit, driver segmentation and out-of-time zone model comparisons."""
from collections import Counter, defaultdict
import itertools
import json
import math
import random
from statistics import mean
from common import WORK, db, write_csv, write_json
from stats import paired, quant
from models import predict, BID_WIN, VALID_END, TEST_END, EMBARGO

c=db()
model=json.loads((WORK/'models.json').read_text())
relation={
 'including_late_completed':'''WITH a AS (SELECT shift_id,count(*) n,sum(bid_price) gross FROM bid_features
 WHERE completed=1 AND in_shift=1 GROUP BY shift_id)
 SELECT count(*) shifts,sum(s.rides=coalesce(a.n,0)) rides_match,
 sum(s.earnings=coalesce(a.gross,0)) earnings_match,sum(a.n) completed,sum(a.gross) gross
 FROM shifts s LEFT JOIN a USING(shift_id)''',
 'late_completion_quantiles':'SELECT done_ts-shift_end FROM bid_features WHERE completed=1 AND in_shift=1 AND done_ts>shift_end',
 'overlap_quantiles':'SELECT min(prior_end,done_ts)-accept_ts FROM completed_rides WHERE accept_ts<prior_end',
 'posted_vs_final_quantiles':'SELECT final_price-passenger_price FROM orders WHERE final_price IS NOT NULL',
 'fare_vs_final_quantiles':'SELECT final_price-bid_price FROM completed_rides WHERE final_price IS NOT NULL',
 'notification_status':'SELECT status,count(*) n,sum(reaction_ts IS NOT NULL) with_time FROM smart_notifications GROUP BY 1',
 'notice_order_coverage':'SELECT count(DISTINCT order_id) n,count(DISTINCT driver_id) drivers,count(DISTINCT shift_id) shifts FROM smart_notifications',
 'order_coverage_cross':'SELECT (SELECT count(DISTINCT order_id) FROM (SELECT order_id FROM bids UNION ALL SELECT order_id FROM smart_notifications)) AS bid_or_notice',
 'zero_shifts_observed':'SELECT count(*) n,avg(hours) hours,avg(bids) bids,avg(notifications) notices FROM core_shift WHERE completed_rides=0',
 'zone_demand_coverage':'SELECT count(DISTINCT zone) zones,count(*) rows,count(DISTINCT zone||"|"||slot_start) distinct_buckets FROM zone_demand',
 'zone_distance_coverage':'SELECT count(DISTINCT zone_a) zones,count(*) rows,count(DISTINCT zone_a||"|"||zone_b) distinct_pairs,min(distance_km) min_km,max(distance_km) max_km FROM zone_distances',
 'source_summary':'SELECT source,count(*) n,avg(win) win,avg(completed) completion,avg(CASE WHEN completed=1 THEN bid_price END) done_gross,avg(premium_pct) premium FROM bid_features GROUP BY 1',
 'pickup_sum_vs_duration':'SELECT sum(pickup_s) s,sum(pickup_m) m FROM completed_rides WHERE pickup_s>done_ts-accept_ts',
 'completion_after_order_cancel':'SELECT count(*) n FROM completed_rides r JOIN orders o USING(order_id) WHERE o.cancel_ts IS NOT NULL AND o.cancel_ts<r.done_ts',
 'offer_bands':"""SELECT CASE WHEN passenger_price<recommended_price THEN 'below_recommended'
   WHEN passenger_price=recommended_price THEN 'equal' ELSE 'above' END AS group_name,
   count(*) n,avg(win) win,avg(completed) completion,avg(pickup_m) pickup_m,avg(bid_price) bid_price
   FROM bid_features WHERE day>=17 AND recommended_price IS NOT NULL GROUP BY 1""",
 'order_length':"""SELECT CASE WHEN trip_duration_s<360 THEN 'short<6min'
   WHEN trip_duration_s<900 THEN 'medium6–15min' ELSE 'long>=15min' END AS group_name,
   count(*) n,avg(cycle_gross_hour) hourly,avg(gross_km) per_km,avg(bid_price) gross
   FROM ride_choice WHERE day>=17 AND cycle_gross_hour BETWEEN .01 AND 10000 GROUP BY 1""",
}
recon={}
for k,q in relation.items():
    rows=c.execute(q)
    recon[k]=quant(x[0] for x in rows) if k.endswith('_quantiles') else [dict(x) for x in rows]

# Leakage controlled pairwise prediction ablation, same test rows.
loss=defaultdict(list)
for r in c.execute(BID_WIN,(VALID_END,TEST_END-EMBARGO)):
    y=r['y']
    p=predict(model['win_personal'],r)
    q=predict(model['win_market'],r)
    z=predict(model['win_price_pickup'],r)
    ll=lambda p:-math.log(p if y else 1-p)
    loss['personal_vs_market'].append((r['driver'],ll(p)-ll(q)))
    loss['market_vs_simple'].append((r['driver'],ll(q)-ll(z)))
ablation={k:paired(x) for k,x in loss.items()}

# Observed efficiency on fixed revenue bands helps identify feasible exemplars;
# cannot identify the effect of changing a policy for those same shifts.
control_rows=[]
for grp in range(1,7):
    q="""SELECT * FROM shift_metrics WHERE day>=17 AND gross>=? AND gross<?
       AND hours>=.25 AND pickup_km>0 AND bids>0"""
    s=list(c.execute(q,(grp*250,(grp+1)*250)))
    order=sorted(s,key=lambda x:x['hours'])
    if len(s)<20: continue
    for tag,group in [('low_time',order[:len(s)//4]),('high_time',order[-len(s)//4:])]:
        control_rows.append(dict(gross_band=grp*250,group=tag,n=len(group),drivers=len({x['driver_id'] for x in group}),
          hours=mean(x['hours'] for x in group),gross=mean(x['gross'] for x in group),
          bids=mean(x['bids'] for x in group),pickup_km=mean(x['pickup_km'] for x in group),
          notifications=mean(x['notifications'] for x in group),rides=mean(x['completed_rides'] for x in group)))
write_csv('efficiency_matched_bands.csv',control_rows)

def profiles(start,end,nb):
    q="""SELECT b.driver_id,count(*) bids,avg(b.source='feed') feed,
        avg(b.premium>0) premium, avg(b.passenger_price) price,
        avg(b.trip_duration_s)/60.0 trip,avg(b.pickup_m)/1000.0 pickup,avg(b.win) win,
        3600.0*count(*)/nullif(max(b.bid_ts)-min(b.bid_ts),0) bids_calendar
      FROM bid_features b WHERE day>=? AND day<? AND in_shift=1 AND age_s>=0
        AND passenger_price>0 AND pickup_m>=0
      GROUP BY b.driver_id HAVING count(*)>=?"""
    return {r['driver_id']:dict(r) for r in c.execute(q,(start,end,nb))}
tr,te=profiles(0,14,20),profiles(17,21,10)
features=['feed','premium','price','trip','pickup','win']
stats={}
for f in features:
    q=quant(r[f] for r in tr.values())
    stats[f]=[q['p25'],q['p50'],max(.00001,q['p75']-q['p25']),q['p95']]
def pack(r):
    return [(max(lo,min(hi,r[f]))-med)/scale for f,(lo,med,scale,hi) in stats.items()]
def dist(a,b): return sum((x-y)**2 for x,y in zip(a,b))
vec={k:pack(v) for k,v in tr.items()}
best=None
for seed in (11,37,83,247,351):
    rnd=random.Random(seed)
    cent=[vec[k] for k in rnd.sample(list(vec),4)]
    for _ in range(70):
        groups=[[] for z in cent]
        for k,v in vec.items(): groups[min(range(len(cent)),key=lambda i:dist(v,cent[i]))].append(v)
        updated=[[mean(v) for v in zip(*g)] if g else cent[i] for i,g in enumerate(groups)]
        if updated==cent: break
        cent=updated
    inertia=sum(min(dist(v,z) for z in cent) for v in vec.values())
    if best is None or inertia<best[0]: best=(inertia,cent)
cent=best[1]
assign=lambda a:min(range(len(cent)),key=lambda i:dist(a,cent[i]))
labels={k:assign(v) for k,v in vec.items()}
labels_test={k:assign(pack(v)) for k,v in te.items()}
same=[(k,v,labels_test[k]) for k,v in labels.items() if k in labels_test]
pairs=Counter((a,b) for _,a,b in same)
aa,bb=Counter(a for _,a,b in same),Counter(b for _,a,b in same)
comb=lambda n:n*(n-1)/2
expected=sum(comb(v) for v in aa.values())*sum(comb(v) for v in bb.values())/max(1,comb(len(same)))
ari=(sum(comb(v) for v in pairs.values())-expected)/max(1e-9,(sum(comb(v) for v in aa.values())+sum(comb(v) for v in bb.values()))/2-expected)
report=[]
for k in range(4):
    train=[tr[d] for d,a in labels.items() if a==k]
    test=[te[d] for d,a,b in same if a==k]
    report.append(dict(segment=k+1,train_drivers=len(train),test_drivers=len(test),
         test_same_segment=sum(a==b for _,a,b in same if a==k),**{f:mean(x[f] for x in train) for f in features},
         **{f'test_{f}':mean(x[f] for x in test) if test else None for f in features}))
write_csv('driver_segments.csv',report)
write_csv('driver_segment_assignments.csv',[dict(driver_id=k,train_segment=v+1,test_segment=labels_test.get(k,-1)+1) for k,v in labels.items()],WORK)

# Forecast next 15/30/60-minute realized revenue only inside observable shift
# windows. Tabular supervised regression adds pressure to historical priors.
# Markov time steps use the most recent observed destination by horizon.
query="""SELECT r.driver_id,r.done_ts,r.to_zone, (r.done_ts/3600)%24 h,r.future_15,r.future_30,r.future_60,
  (SELECT 1.0*d.orders/(1+d.drivers_in_feed) FROM zone_demand d WHERE d.zone=r.to_zone
    AND d.slot_start BETWEEN (r.done_ts/900)*900-3600 AND (r.done_ts/900)*900-900
    ORDER BY d.slot_start DESC LIMIT 1) AS pressure,
  coalesce((SELECT q.to_zone FROM completed_rides q WHERE q.shift_id=r.shift_id AND q.driver_id=r.driver_id
    AND q.done_ts>r.done_ts AND q.done_ts<=r.done_ts+900 ORDER BY q.done_ts DESC LIMIT 1),r.to_zone) AS nextz
FROM ride_choice r WHERE r.done_ts>=? AND r.done_ts<?"""
def pressure_group(x):
    return -1 if x is None else 0 if x<.4 else 1 if x<1 else 2
observed=defaultdict(lambda:[0,0.])
transition=defaultdict(Counter)
for x in c.execute(query,(0,14*86400-3600)):
    z,h,time=x['to_zone'],x['h']//4,x['h']
    if x['future_15'] is not None: transition[(z,h)][x['nextz']]+=1
    pg=pressure_group(x['pressure'])
    for i in (15,30,60):
        y=x[f'future_{i}']
        if y is not None:
            for prefix,key in [('hour',h),('ztime',f'{z}|{h}'),('ml',f'{z}|{h}|{pg}')]:
                t=observed[(i,prefix,key)]
                t[0]+=1;t[1]+=y
def shrink(i,level,key,prior,k):
    n,s=observed[(i,level,key)]
    return (s+k*prior)/(n+k)
def model_zone(i,z,h):
    return shrink(i,'ztime',f'{z}|{h}',shrink(i,'hour',h,model['zone_value']['global'][str(i)],100),75)
markov={}
for h in range(6):
    zs={z for z,k in transition if k==h}
    v={z:0. for z in zs}
    for step in range(1,5):
        v={z:model_zone(15,z,h)+sum(n*v.get(j,model['zone_value']['global']['15']*(step-1)) for j,n in transition[(z,h)].items())/
           sum(transition[(z,h)].values()) for z in zs}
        if step in (1,2,4): markov[(step*15,h)]=v
err=defaultdict(lambda:[0,0.,0.])
zone_contrast=[]
for x in c.execute(query,(17*86400,21*86400-3600)):
    z,h,pg=x['to_zone'],x['h']//4,pressure_group(x['pressure'])
    for i in (15,30,60):
        y=x[f'future_{i}']
        if y is None: continue
        glob=model['zone_value']['global'][str(i)]
        ht=shrink(i,'hour',h,glob,100)
        direct=model_zone(i,z,h)
        rich=shrink(i,'ml',f'{z}|{h}|{pg}',direct,100)
        mr=markov[(i,h)].get(z,glob)
        if i==30: zone_contrast.append((x['driver_id'],abs(direct-y)-abs(ht-y)))
        for k,val in [('global',glob),('hour_of_day',ht),('zone_hours',direct),('markov',mr),('zone_hours_market',rich)]:
            item=err[(i,k)]
            item[0]+=1;item[1]+=abs(y-val);item[2]+=(y-val)**2
forecasts=[dict(horizon_min=i,model=k,n=n,mae=ae/n,rmse=math.sqrt(se/n)) for (i,k),(n,ae,se) in err.items()]
write_csv('zone_forecast_metrics.csv',forecasts)
write_json('extended.json',dict(audit=recon,win_ablation=ablation,
   cluster_test_drivers=len(same),cluster_agreement=sum(a==b for _,a,b in same)/max(1,len(same)),ari=ari,
   H6_zone_vs_time=paired(zone_contrast),zones=forecasts),WORK)
print('extended',recon['including_late_completed'], 'MAE change',paired(zone_contrast), 'segment ARI',ari,flush=True)
