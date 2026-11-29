"""Train market, exposure, behavior and service from December 1–14 only."""
from bisect import bisect_left,bisect_right
from collections import Counter,defaultdict
import json,math,random
from common import *
from model import *

rng=random.Random(5581)
c=db()
stats={k:Totals() for k in ('exposure','action','notice_rate','notice_bid','notice_reaction','win','complete')}
samples={k:Samples(rng) for k in ('refresh','wave','notice_delay','premium','win_delay','loss_block','abort_block','pickup_s','ride_factor','pickup_m','notice_pick','notice_price_factor','notice_markup','return_delay')}
counts=Counter()
lifetime=defaultdict(Counter)
durations=Samples(rng,15000)
visibility_duration=Samples(rng,20000)
for t,w,cancel,seen in c.execute('''
 SELECT created_ts,first_win,cancel_ts,nullif(last_train,-1) FROM orders 
 LEFT JOIN closes USING(order_id) LEFT JOIN visibility USING(order_id)
 WHERE created_ts<? 
''',(TRAIN,)):
    closes=sorted((x,k) for x,k in ((w,'win'),(cancel,'cancel')) if x is not None and t<=x<TRAIN)
    if closes: sec,kind=closes[0][0]-t,closes[0][1]
    else: sec,kind=max(0,min(TRAIN-1,seen or t)-t),'censor'
    for k in ('*',str(band(t))):lifetime[k][sec,kind]+=1
    if seen is not None and seen<TRAIN:visibility_duration.add('*',max(0,seen-t))
    if kind!='censor':durations.add('*',sec)
lookback=max(60,quantile(sorted(visibility_duration['*']),.995))
def survival(count):
    ts=sorted({t for t,k in count})
    n=sum(count.values());s=1.;ans=[]
    for t in ts:
        w,ca,cen=(count[t,k] for k in ('win','cancel','censor'))
        if w+ca:
            inc=s*(w+ca)/n
            s-=inc
            ans.append((t,1-s,ca/(w+ca)))
        n-=w+ca+cen
    return ans
surv={k:survival(cs) for k,cs in lifetime.items()}
dump(OUT/'lifecycle.json',dict(training_counts={k:sum(v for (t,k0),v in lifetime['*'].items() if k0==k) for k in ('win','cancel','censor')},
    exposure_support_s=lookback,observed_close_quantiles={str(q):quantile(sorted(durations['*']),q) for q in (.25,.5,.75,.95)},
    last_exposure_quantiles={str(q):quantile(sorted(visibility_duration['*']),q) for q in (.25,.5,.75,.95,.995)},
    km_close={str(t):next((x[1] for x in reversed(surv['*']) if x[0]<=t),0) for t in (15,30,60,120,300,600,1800)}))
cohort=list(c.execute('SELECT s.* FROM shifts s JOIN cohort USING(shift_id) WHERE shift_end<=? ORDER BY shift_start',(TRAIN,)))
by_day=defaultdict(list)
for r in cohort:by_day[r['shift_start']//DAY].append(r)
choice_cases=[]
groups={ (r[0],r[1]):r[2]/(1+r[3]) for r in c.execute('SELECT zone,slot_start,orders,drivers_in_feed FROM zone_demand WHERE slot_start<?',(TRAIN,))}
for b in c.execute('''
 SELECT b.*,o.cancel_ts,q.first_win FROM bid_features b JOIN orders o USING(order_id)
 LEFT JOIN closes q USING(order_id) WHERE in_shift=1 AND b.bid_ts>=0 AND b.bid_ts<? AND age_s>=0
 AND b.pickup_m>=0 AND b.passenger_price>0
''',(TRAIN-21600,)):
    t=b['bid_ts'];source=b['source'];m=demand(groups,b['from_zone'],t)
    o=(b['order_id'],b['created_ts'],b['from_zone'],b['to_zone'],b['passenger_price'],b['trip_duration_s'],b['trip_distance_m'])
    d=b['pickup_m'];k=auction_keys(o,source,t,d,b['bid_price'],m)
    if (b['cancel_ts'] is not None and b['cancel_ts']<t) or (b['first_win'] is not None and b['first_win']<t):
        counts['bids_after_recorded_close']+=1;continue
    stats['win'].add(k,b['win'])
    for h in ('*',source,key(source,band(t)),key(source,band(t),pickup_bin(d))):
        samples['premium'].add(h,b['bid_price']/b['passenger_price'])
    if not b['win']:continue
    stats['complete'].add(k,b['completed'])
    lag=b['accept_ts']-t
    samples['win_delay'].add(source,max(0,lag))
    if b['completed']:
        if b['pickup_s']>=0 and b['pickup_s']<=b['done_ts']-b['accept_ts']:
            samples['pickup_s'].add(str(pickup_bin(d)),b['pickup_s'])
            x=(b['done_ts']-b['accept_ts']-b['pickup_s'])/max(1,b['trip_duration_s'])
            if x>0:
                samples['ride_factor'].add(str(bisect_right((360,900,1200),b['trip_duration_s'])),x)
    elif b['cancel_ts'] is not None and b['cancel_ts']>=b['accept_ts']:
        samples['abort_block'].add('*',b['cancel_ts']-b['accept_ts'])
for t,n in c.execute('''WITH q AS (
 SELECT bid_ts,win, lead(bid_ts) OVER(PARTITION BY shift_id ORDER BY bid_ts,bid_id) nxt FROM bid_features WHERE in_shift=1
 ) SELECT bid_ts,nxt FROM q WHERE win=0 AND nxt IS NOT NULL AND nxt<? AND nxt>=bid_ts''',(TRAIN,)):
    samples['loss_block'].add('*',n-t)

def panel(c,sid):
    records=[]; last=-999999999
    for t,z,r,ids,p in c.execute('SELECT t,zone,radius,ids,pickups FROM feed WHERE shift_id=? ORDER BY t,rowid',(sid,)):
        if t-last<15:continue
        ds=dict(zip(map(int,ids.split(';')) if ids else (),map(int,p.split(';')) if p else ()))
        records.append((t,z,r,ds));last=t
    return records

def busy_at(busy,t):
    return any(a<=t<b for a,b in busy)

def alive(o,t):return all(x is None or x>=t for x in o[8:10])
for day,shifts in sorted(by_day.items()):
    idx=MarketIndex(c,day*DAY,(day+1)*DAY+14400,lookback)
    for sh in shifts:
        sid=sh['shift_id']
        feed=panel(c,sid)
        if len(feed)<2:continue
        bids=[dict(x) for x in c.execute('SELECT * FROM bid_features WHERE shift_id=? AND in_shift=1 ORDER BY bid_ts,bid_id',(sid,))]
        bs={x['order_id']:x for x in bids if x['source']=='smartnotif'}
        times=[x['bid_ts'] for x in bids]
        notices=[dict(x) for x in c.execute('SELECT * FROM smart_notifications WHERE shift_id=? AND sent_ts BETWEEN ? AND ? ORDER BY sent_ts',(sid,sh['shift_start'],sh['shift_end']))]
        ntx=[x['sent_ts'] for x in notices]
        busy=[]
        for b in bids:
            if not b['win']:continue
            o=idx.ids.get(b['order_id'])
            end=b['done_ts'] if b['done_ts'] is not None else o[8] if o and o[8] is not None else sh['shift_end']
            if end>=b['accept_ts']:busy.append((b['accept_ts'],min(end,sh['shift_end'])))
        feedtimes=[x[0] for x in feed]
        for a,b in busy:
            p=bisect_left(feedtimes,b)
            if p<len(feed):samples['return_delay'].add('*',feedtimes[p]-b)
        before=set()
        for j,(t,z,r,xs) in enumerate(feed):
            m=demand(idx.market,z,t)
            counts['train_panels']+=1
            stop=feed[j+1][0] if j+1<len(feed) else sh['shift_end']
            dt=stop-t
            if dt<=0:continue
            if j+1<len(feed):
                samples['refresh'].add('*',dt);samples['refresh'].add(str(band(t)),dt)
            # Stop at the first known transition out of idle. A snapshot is
            # person-time at risk, not a rejection or a decision.
            if not busy_at(busy,t):
                until=min([stop,*[a for a,b in busy if t<a<stop]])
                bs0=[b for b in bids[bisect_left(times,t):bisect_left(times,until)] if b['source']=='feed']
                if until>t:
                    stats['action'].add(action_keys(z,t,m,len(xs)),len(bs0)/(until-t),until-t)
                for b in bs0:
                    if b['order_id'] not in xs:counts['feed_bid_without_set']+=1;continue
                    al=[(idx.ids[o],d) for o,d in xs.items() if o in idx.ids and idx.ids[o][1]<=t and alive(idx.ids[o],t)]
                    picked=next((k for k,(o,d) in enumerate(al) if o[0]==b['order_id']),None)
                    if picked is not None and len(al)>1:
                        choice_cases.append(([features(x,t) for x in al],picked))
            nn=bisect_left(ntx,stop)-bisect_left(ntx,t)
            stats['notice_rate'].add(notice_keys(z,t,m),nn/dt,dt)
            if j%4==0 and z in idx.zones:
                pool=list(idx.active(z,t,r,lookback,alive))
                pos=[];neg=[]
                for o,d in pool:
                    (pos if o[0] in xs else neg).append((o,d))
                counts['positive_in_risk']+=len(pos)
                counts['positive_total_panels']+=len(xs)
                counts['negative_risk']+=len(neg)
                selected=rng.sample(neg,min(50,len(neg)))
                counts['negative_sampled']+=len(selected)
                for a,y,w in ((pos,1,1),(selected,0,len(neg)/max(1,len(selected)))):
                    for o,d in a:
                        sticky=int(o[0] in before)
                        stats['exposure'].add(exp_keys(sticky,d,t-o[1],t,m,z),y,w)
                        if y:
                            samples['pickup_m'].add(key(z,o[2]),xs[o[0]])
                            samples['pickup_m'].add(str(dist_bin(d)),xs[o[0]])
            before=set(xs)
        for n in notices:
            t=n['sent_ts'];z=n['driver_zone'];wave=n['wave'];m=demand(idx.market,z,t)
            samples['wave'].add('*',wave);samples['wave'].add(str(band(t)),wave)
            samples['notice_pick'].add(str(wave),n['pickup_m'])
            o=idx.ids.get(n['order_id'])
            if o and o[4]>0:
                samples['notice_price_factor'].add(str(wave),n['price']/o[4])
            reacted=n['reaction_ts'] is not None and n['reaction_ts']>=t
            stats['notice_reaction'].add((str(wave),key(wave,pickup_bin(n['pickup_m']),band(t))),int(reacted))
            if reacted:
                samples['notice_delay'].add(str(wave),n['reaction_ts']-t)
                b=bs.get(n['order_id'])
                matched=b is not None and t<=b['bid_ts']<=t+180
                stats['notice_bid'].add((str(wave),key(wave,pickup_bin(n['pickup_m']),band(t))),int(matched))
                if matched and n['price']>0:samples['notice_markup'].add(str(wave),b['bid_price']/n['price'])
    print('fitted day',day+1,flush=True)
# Multinomial logit on reconstructed historical choice sets.
beta=[0.]*4
for iteration in range(42):
    gradient=[0.]*4
    for al,j in choice_cases:
        a=[sum(x*y for x,y in zip(v,beta)) for v in al];mx=max(a);p=[math.exp(x-mx) for x in a];total=sum(p)
        for k in range(4):gradient[k]+=al[j][k]-sum(v[k]*w for v,w in zip(al,p))/total
    for k in range(4):beta[k]+=.14*(gradient[k]/max(1,len(choice_cases))-.003*beta[k])
counts['choice_sets']=len(choice_cases)
counts['training_shifts']=len(cohort)
model=dict(stats={k:dict(v) for k,v in stats.items()},samples={k:dict(v) for k,v in samples.items()},
   n_samples={k:dict(v.n) for k,v in samples.items()},survival=surv,lookback=lookback,beta=beta,counts=dict(counts))
dump(WORK/'fitted.json',model)
print('trained',beta,counts,flush=True)
