"""Holdout contrasts, operating curves and historical outcome distributions."""
import csv
import json
import math
from collections import defaultdict, Counter
from models import VALID_END, TEST_END, predict
from stats import Contrast, infer, interaction, paired, quant
from common import WORK, db, write_csv, write_json

c=db()
fits=json.loads((WORK/'models.json').read_text())
e={}
TRAIN,TEST=14,17
def sql_rows(q,args=()):
    return c.execute(q,args)
def items(q):
    return [dict(x) for x in c.execute(q)]
def group_summary(q,out):
    ans=items(q)
    write_csv(out+'.csv',ans,WORK)
    return ans
def band(hour):
    return hour//6
def weekend(day):
    return int(day%7>=5)  # 2025-12-01 is a Monday

aud={}
for tab, fields in {
    'shift_metrics':['hours','gross','gross_hour','gross_passenger_hour','gross_km','bids','win_rate',
      'bids_per_ride','notifications','reactions','feed_snapshots','unique_visible_orders','mean_feed_size',
      'pickup_km','trip_km','pickup_s','passenger_s','unclassified_s','between_ride_s','seconds_to_500',
      'margin_low_cost','margin_base_cost','margin_high_cost'],
    'driver_metrics':['gross_hour','gross_km','gross_bid','gross_notice','rides_hour','bids_per_ride','pickup_km_per_1000','win_rate','mean_minutes_to_500_when_reached'],
    'orders':['passenger_price','trip_distance_m','trip_duration_s','recommended_price','final_price'],
    'bids':['pickup_m','pickup_s','bid_price'],
    'ride_choice':['cycle_gross_hour','gross_km','postwait_gross_hour'],
}.items():
    aud[tab]={}
    for f in fields:
        condition=' AND next_accept>=done_ts' if f=='postwait_gross_hour' else ''
        aud[tab][f]=quant((r[0] for r in c.execute(f'SELECT {f} FROM {tab} WHERE {f} IS NOT NULL{condition}')))
write_json('distributions.json',aud,WORK)

price75=quant(r[0] for r in c.execute('SELECT passenger_price FROM ride_choice WHERE day<14 AND passenger_price>0'))['p75']
cheap_vs_dear=Contrast()
pickup=Contrast()
low_p=Contrast(); high_p=Contrast()
high_price_counter=Counter()
zone_rows=[]
reward_pairs=[]
wait_values=[]
price_corr=[]
for r in c.execute("""SELECT driver_id,day,hour,source,passenger_price,bid_price,pickup_m,trip_duration_s,
 cycle_gross_hour,gross_km,postwait_gross_hour,done_ts,to_zone,future_30,next_accept,accept_ts
 FROM ride_choice WHERE day>=17 AND cycle_gross_hour IS NOT NULL AND passenger_price>0 AND pickup_m>=0"""):
    driver,d,h=r['driver_id'],r['day'],r['hour']
    outcome=r['cycle_gross_hour']
    if not 0<outcome<=10000: continue # report robust bound and coverage
    stratum=(band(h),weekend(d),r['source'])
    high=r['passenger_price']>=price75
    cheap_vs_dear.add(driver,stratum,high,outcome)
    high_price_counter['used']+=1
    if high:
        high_price_counter['high_price']+=1
        high_price_counter['high_below_500_per_hour']+=outcome<500
    if r['pickup_m']<=1000 or r['pickup_m']>=3000:
        pickup.add(driver,stratum+(min(6,r['passenger_price']//100),),r['pickup_m']>=3000,outcome)
    v=r['future_30']
    if v is not None and r['done_ts']<=TEST_END-1800:
        base=fits['zone_value']['global']['30']
        zone=fits['zone_value']['zone_hour']['30'].get(f"{r['to_zone']}|{(r['done_ts']//3600)%24//4}",base)
        reward_pairs.append((driver,abs(v-zone)-abs(v-base)))
    if r['next_accept'] is not None and r['next_accept']>=r['done_ts']:
        wait_values.append(r['next_accept']-r['done_ts'])
    price_corr.append((r['passenger_price'],outcome))
e['H1']=cheap_vs_dear.estimate()[0]
e['H6']=paired(reward_pairs)
e['H7']=pickup.estimate()[0]

for r in c.execute("""SELECT driver_id,day,hour,source,pickup_m,pressure,passenger_price,win
 FROM bid_features WHERE day>=17 AND in_shift=1 AND age_s>=0 AND pickup_m>=0 AND passenger_price>0 AND pressure IS NOT NULL"""):
    m,p=r['pickup_m'],r['pressure']
    if not (m<=1000 or m>=3000): continue
    if p<=.4 or p>=1:
        (low_p if p<=.4 else high_p).add(r['driver_id'],(band(r['hour']),weekend(r['day']),r['source'],min(6,r['passenger_price']//100)),m>=3000,r['win'])
e['H8']=interaction(low_p,high_p)

# Frisch–Waugh–Lovell: exact projection on driver × market strata before one
# slope. Controls are fixed effects for interacted daypart/day type; start
# zone in larger samples is analyzed separately in the comparison.
by=defaultdict(list)
for r in c.execute('SELECT * FROM shift_metrics WHERE day>=17 AND hours>=.25'):
    k=(r['driver_id'],band(r['hour']),weekend(r['day']),min(6,int(r['hours'])))
    by[k].append((math.log1p(r['bids']),math.log1p(r['gross'])))
xx=xy=0.
observations=0
residual=defaultdict(list)
for (d,*_),rs in by.items():
    if len(rs)<2: continue
    mx=sum(x for x,y in rs)/len(rs); my=sum(y for x,y in rs)/len(rs)
    for x,y in rs:
        x-=mx;y-=my;xx+=x*x;xy+=x*y
        residual[d].append((x,y))
        observations+=1
beta=xy/xx
e['H2']=infer(beta,[sum(x*(y-beta*x) for x,y in rs)/xx for rs in residual.values()],observations,len(residual))

trained=list(c.execute('SELECT driver_id,sum(gross)/sum(hours) FROM shift_metrics WHERE day<14 GROUP BY driver_id HAVING count(*)>=12 AND sum(hours)>=10'))
cut=quant(v for d,v in trained)['p75']
group={d:v>=cut for d,v in trained}
eff=Contrast()
for r in c.execute('SELECT * FROM shift_metrics WHERE day>=17 AND hours>=.25 AND gross>=250'):
    if r['driver_id'] in group:
        eff.add(r['driver_id'],(min(12,r['gross']//250),band(r['hour']),weekend(r['day']),min(4,int(r['hours']))),group[r['driver_id']],1000*r['bids']/r['gross'])
e['H3']=eff.estimate(min_per_arm=3)[0]

windows=defaultdict(lambda:[0,0,0])
capacity_low=Contrast(); capacity_high=Contrast()
with (WORK/'feed_windows.csv').open(newline='') as f:
    reader=csv.reader(f)
    next(reader)
    for line in reader:
        d,s,day,h,z,n,bid,wait_s=map(int,line)
        if day<17: continue
        j=0 if n==0 else 1 if n<=4 else 2 if n<=14 else 3 if n<=29 else 4 if n<=59 else 5
        g=windows[j]
        g[0]+=1;g[1]+=bid;g[2]+=max(0,wait_s)
        elapsed_band=(d,band(h),weekend(day))
        if 6<=n<=15:
            capacity_low.add(d,elapsed_band,n>=11,bid)
        if 11<=n<=20:
            capacity_high.add(d,elapsed_band,n>=16,bid)
e['H4']=interaction(capacity_low,capacity_high)
capacity_rows=[dict(size=label,n=windows[i][0],bids=windows[i][1],
                 rate=windows[i][1]/max(1,windows[i][0]), mean_wait_when_bid=windows[i][2]/max(1,windows[i][1]))
              for i,label in enumerate(['0','1–4','5–14','15–29','30–59','60+'])]
write_csv('feed_capacity.csv',capacity_rows,WORK)

fatigue=Contrast()
nf=defaultdict(lambda:[0,0,0,0])
curve=[]
reaction=[]
notice_revenue=0
for x in c.execute("""SELECT driver_id AS driver,day,hour,driver_zone AS zone,wave,sent_ts-shift_start AS elapsed,
 pressure,recent,price,pickup_m AS pickup,accepted,engaged,linked_completed,linked_price, response_s
 FROM notice_features WHERE day>=17 AND sent_ts BETWEEN shift_start AND shift_end"""):
    done=x['linked_completed'] or 0
    group_n=min(x['recent'],8)
    z=nf[group_n]
    z[0]+=1;z[1]+=x['engaged'];z[2]+=x['accepted'];z[3]+=done
    if x['response_s'] is not None and x['response_s']>=0: reaction.append(x['response_s'])
    if x['pickup'] is None or x['price'] is None: continue
    if x['recent']==0 or x['recent']>=3:
        fatigue.add(x['driver'],(x['driver'],band(x['hour']),x['wave'],min(4,x['pickup']//1000)),x['recent']>=3,x['engaged'])
    curve.append((predict(fits['notice_market'],x),done,(x['linked_price'] or 0)*done,x['driver']))
e['H5']=fatigue.estimate(min_per_arm=3)[0]
curve.sort(key=lambda x:x[0],reverse=True)
den=sum(x[1] for x in curve)
revenues=sum(x[2] for x in curve)
ret=[]
for keep in (0,.10,.20,.30,.40,.50,.60,.70,.75,.8,.85,.90,.95,1):
    retained=curve[:round(keep*len(curve))]
    ret.append(dict(keep_share=keep,n=len(curve),kept=len(retained),completions_all=den,
        completion_share=sum(x[1] for x in retained)/max(1,den),
        gross_share=sum(x[2] for x in retained)/max(1,revenues)))
write_csv('notice_retention.csv',ret)
retained_thresholds=[]
current_gross=current_done=0
targets=[.95,.98,.99,1.]
for pos,(_,done,gross,_) in enumerate(curve,1):
    current_gross+=gross;current_done+=done
    while targets and current_gross>=targets[0]*revenues-1e-8:
        goal=targets.pop(0)
        retained_thresholds.append(dict(target_gross=goal,keep_share=pos/len(curve),
                      gross_share=current_gross/revenues,completion_share=current_done/den,kept=pos))
    if not targets: break
write_csv('notice_retention_thresholds.csv',retained_thresholds)
clusters=defaultdict(lambda:[0,0])
for pos,(_,done,gross,driver) in enumerate(curve):
    clusters[driver][0]+=gross
    clusters[driver][1]+=gross*(pos<round(.95*len(curve)))
ratio=sum(v[1] for v in clusters.values())/revenues
e['H12_logged_retention']=infer(ratio,[ (a-ratio*t)/revenues for t,a in clusters.values() ],len(curve),len(clusters))

write_csv('notice_fatigue.csv',[dict(recent=k,n=v[0],reaction=v[1]/v[0],accept=v[2]/v[0],completion=v[3]/v[0]) for k,v in sorted(nf.items())],WORK)

group_summary('SELECT wave,count(*) n,avg(engaged) reaction,avg(accepted) AS accepted,avg(status="acceptFailed") failed,avg(coalesce(linked_completed,0)) completion,avg(linked_bid IS NOT NULL) subsequent_bid,avg(CASE WHEN linked_completed=1 THEN linked_price END) avg_gross FROM notice_features GROUP BY wave ORDER BY wave','notice_wave')
group_summary("""SELECT CASE WHEN premium_pct<-.001 THEN '1: ниже' WHEN premium_pct<.001 THEN '2: паритет'
 WHEN premium_pct<=.05 THEN '3: 0–5%' WHEN premium_pct<=.10 THEN '4: 5–10%' WHEN premium_pct<=.20 THEN '5: 10–20%'
 WHEN premium_pct<=.40 THEN '6: 20–40%' ELSE '7: >40%' END band,
 count(*) n,avg(win) win,avg(completed) completion
 FROM bid_features WHERE day>=17 AND in_shift=1 AND age_s>=0 AND premium_pct IS NOT NULL GROUP BY 1 ORDER BY 1""",'bid_premium')
group_summary("""SELECT min(10,pickup_m/500) bin,count(*) n,avg(win) win,avg(completed) completion
 FROM bid_features WHERE day>=17 AND in_shift=1 AND age_s>=0 AND pickup_m>=0 GROUP BY 1 ORDER BY 1""",'bid_pickup')
group_summary("""SELECT min(12,passenger_price/100) bin,count(*) n,avg(cycle_gross_hour) gross_hour,
 avg(postwait_gross_hour) with_wait,avg(gross_km) gross_km
 FROM ride_choice WHERE day>=17 AND next_accept>=done_ts AND cycle_gross_hour BETWEEN .01 AND 10000 AND passenger_price>0 GROUP BY 1 ORDER BY 1""",'price_cycle')
group_summary('SELECT from_zone,to_zone,count(*) rides FROM completed_rides GROUP BY 1,2','transitions')
group_summary('SELECT zone,(slot_start/3600)%24 AS hour,avg(orders) avg_orders,avg(drivers_in_feed) AS avg_drivers FROM zone_demand GROUP BY 1,2','zone_demand_map')
group_summary('SELECT to_zone,(done_ts/3600)%24 AS hour,avg(future_30) AS gross,count(future_30) AS n FROM ride_choice WHERE day>=17 AND future_30 IS NOT NULL GROUP BY 1,2','zone_return_map')
group_summary('SELECT to_zone,count(future_30) n,avg(future_30) AS gross,avg(CASE WHEN next_accept>=done_ts THEN next_accept-done_ts END) wait_s FROM ride_choice WHERE day>=17 AND future_30 IS NOT NULL GROUP BY 1 ORDER BY 3 DESC','zone_value_observed')
group_summary("""SELECT min(16,cast(hours*2 AS INT)) AS duration_bin,count(*) n,avg(gross) gross,avg(bids) bids,avg(notifications) notifications,avg(pickup_km) pickup FROM shift_metrics GROUP BY 1 ORDER BY 1""",'shift_duration')
for name,expr in [('bids','min(60,bids)/3'),('notifications','min(150,notifications)/10'),('pickup','cast(min(40,pickup_km)/2 AS INT)')]:
    group_summary(f'SELECT {expr} bin,count(*) n,avg(gross) gross,avg({name if name!="pickup" else "pickup_km"}) AS value FROM shift_metrics GROUP BY 1 ORDER BY 1',name+'_gross')
group_summary('SELECT min(40,cast(gross_hour/50 AS INT)) bin,count(*) n FROM shift_metrics WHERE gross_hour IS NOT NULL GROUP BY 1 ORDER BY 1','hour_hist')
group_summary("""WITH ticks(m) AS (VALUES(0),(15),(30),(45),(60),(75),(90),(105),(120),(150),(180),(240)),
 pop AS (SELECT s.shift_id,t.m,s.shift_start,s.shift_end FROM shifts s CROSS JOIN ticks t WHERE s.shift_end-s.shift_start>=t.m*60),
 series AS (SELECT m,coalesce((SELECT sum(r.bid_price) FROM completed_rides r WHERE r.shift_id=pop.shift_id AND r.done_ts<=pop.shift_start+pop.m*60),0) AS g FROM pop)
 SELECT m,count(*) n,avg(g) gross FROM series GROUP BY m ORDER BY m""",'gross_trajectory')
elapsed=items("""SELECT count(*) n,
 avg(unclassified_s/3600.) AS unclassified_hours,avg(hours) hours,
 avg(pickup_s/3600.) AS pickup_hours,avg(passenger_s/3600.) AS trip_hours,
 avg(occupied_s_union/3600.) AS occupied_hours, avg(gross>0) AS share_positive,
 avg(seconds_to_500 IS NOT NULL) share_reached_500 FROM shift_metrics""")[0]
coverage=items('SELECT count(feed_snapshots) shift_covered,sum(feed_snapshots) n_snapshots,sum(visible_order_slots) offers FROM shift_metrics')[0]
economics=dict(high_price_threshold=price75,high_price_counts=high_price_counter,
    next_observed_wait=quant(wait_values),notification_reaction_s=quant(reaction),
    elapsed=elapsed,feed_coverage=coverage,notice_retention=ret, H3_training_drivers=len(trained),
    H3_productivity_cut=cut)
write_json('economics.json',economics,WORK)
write_json('observed_effects.json',e,WORK)
print('observed',e,flush=True)
