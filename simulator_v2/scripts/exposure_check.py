"""Held-out risk-set accuracy. Known past closure is permissible in this diagnostic."""
import json,math,random
from collections import defaultdict,Counter
from common import *
from engine import Fitted
from model import MarketIndex,demand,feed_exp_keys,conditional,auction_keys

c=db()
fit=Fitted(json.loads((WORK/'calibrated.json').read_text()))
rng=random.Random(871)
groups=defaultdict(list)
for r in c.execute('SELECT s.* FROM shifts s JOIN cohort USING(shift_id) WHERE shift_start>=? ORDER BY shift_start',(TRAIN,)):
    if r['shift_id']%6==0:groups[r['shift_start']//DAY].append(r)
allrows=[]
support=defaultdict(lambda:[0,0,0,0])
misses=Counter()
reach=fit.feed_reach
for day,ss in sorted(groups.items()):
    idx=MarketIndex(c,day*DAY,max(s['shift_end'] for s in ss),fit.data['lookback'])
    counts=defaultdict(lambda:[0.]*7)
    for s in ss:
        before=set();last=-99999999;j=0;seen=set()
        logged={x[0] for x in c.execute("SELECT order_id FROM bids WHERE shift_id=?",(s["shift_id"],))}
        for t,z,r,ids,distances in c.execute('SELECT t,zone,radius,ids,pickups FROM feed WHERE shift_id=? ORDER BY t,rowid',(s['shift_id'],)):
            if t-last<15:continue
            last=t;j+=1
            observed_ds=dict(zip(map(int,ids.split(';')),map(int,distances.split(';')))) if ids and distances else {}
            view=set(observed_ds)
            if j%7==0:
                m=demand(idx.market,z,t)
                alive=lambda o,t:all(x is None or x>=t for x in o[8:])
                items=[(o,g) for o,g,_ in reach.candidates(idx,z,t,r,fit.data['lookback'],alive)]
                c0=counts['coverage'];c0[0]+=len(view); active={o[0] for o,g in items}
                c0[1]+=len(view&active)
                c0[2]+=sum(idx.dist[z,o[2]]<=r for o,g in items if o[0] in view)
                fold='validation' if day<17 else 'test'
                for oid in view-active:
                    oo=idx.ids.get(oid)
                    if oo is None:reason='outside_loaded_time'
                    elif oo[1]>t:reason='before_creation'
                    elif t-oo[1]>fit.data['lookback']:reason='after_age_support'
                    elif (z,oo[2]) not in idx.dist:reason='no_matrix_distance'
                    elif any(a is not None and a<t for a in oo[8:]):reason='after_recorded_close'
                    elif idx.dist[z,oo[2]]>r:reason='outside_supported_radius'
                    else:reason='other'
                    misses[fold,reason]+=1
                neg=[(o,d) for o,d in items if o[0] not in view];n=min(32,len(neg))
                pos=[(o,d) for o,d in items if o[0] in view]
                for o,d in pos:
                    oid=o[0]
                    if oid in seen:continue
                    seen.add(oid)
                    k=auction_keys(o,'feed',t,observed_ds[oid],o[4],demand(idx.market,o[2],t))
                    n0=fit.data['stats']['win'].get(k[-1],(0,0))[0]
                    a=support[('validation' if day<17 else 'test','linked' if oid in logged else 'unbid')]
                    a[0]+=1;a[1]+=n0==0;a[2]+=n0>=20;a[3]+=fit.prob('win',k)
                for xs,w,y in ((pos,1,1),(rng.sample(neg,n),len(neg)/max(1,n),0)):
                    for o,d in xs:
                        sticky=int(o[0] in before)
                        a=counts[str(sticky)]
                        ks=feed_exp_keys(sticky,d,t-o[1],t,m,z)
                        p=fit.prob('feed_exposure',ks)
                        base=conditional((str(sticky),),fit.data['stats']['feed_exposure'],45)
                        a[0]+=w;a[1]+=y*w;a[2]+=p*w;a[3]+=(p-y)**2*w;a[4]+=(base-y)**2*w
                        a[5]+=1
            before=view
    for k,v in counts.items():
        if k=='coverage':
            allrows.append(dict(day=day+1,split='validation' if day<17 else 'test',group='coverage',denominator=v[0],observed=v[1]/max(1,v[0]),
                              predicted='',brier='',sticky_only_brier='',sampled='',old_matrix_coverage=v[2]/max(1,v[0])))
        else:
            allrows.append(dict(day=day+1,split='validation' if day<17 else 'test',group='previously_shown' if k=='1' else 'new',
                denominator=v[0],observed=v[1]/v[0],predicted=v[2]/v[0],brier=v[3]/v[0],sticky_only_brier=v[4]/v[0],sampled=int(v[5]),old_matrix_coverage=''))
    print('exposure check day',day+1,flush=True)
write(OUT/'exposure_validation.csv',allrows)

write(OUT/'bid_support.csv',[dict(split=p,group=q,n=n,zero_context=zero/n,at_least_20=solid/n,mean_score=pp/n) for (p,q),(n,zero,solid,pp) in sorted(support.items())])

write(OUT/'exposure_missing_reasons.csv',[dict(split=f,reason=k,n=v) for (f,k),v in sorted(misses.items())])
