"""Select shrinkage for historical auction predictions on validation only."""
import json,math
from collections import defaultdict
from common import *
from model import *

c=db()
model=json.loads((WORK/'fitted.json').read_text())
groups={(r[0],r[1]):r[2]/(1+r[3]) for r in c.execute('SELECT zone,slot_start,orders,drivers_in_feed FROM zone_demand')}
q="""SELECT b.*,q.first_win,o.cancel_ts FROM bid_features b
 JOIN orders o USING(order_id) LEFT JOIN closes q USING(order_id)
 WHERE bid_ts>=? AND bid_ts<? AND in_shift=1 AND age_s>=0 AND b.passenger_price>0 AND pickup_m>=0
 AND (first_win IS NULL OR first_win>=bid_ts) AND (cancel_ts IS NULL OR cancel_ts>=bid_ts)"""
trials=[];cal=[]
for g in ('win','complete'):
    test_k=(10,45,180,720)
    selected=None
    for split,start,end in (('validation',TRAIN,VALID-21600),('test',VALID,END-21600)):
        eligible=[]
        for b in c.execute(q,(start,end)):
            if g=='complete' and not b['win']:continue
            o=(b['order_id'],b['created_ts'],b['from_zone'],b['to_zone'],b['passenger_price'])
            keys=auction_keys(o,b['source'],b['bid_ts'],b['pickup_m'],b['bid_price'],demand(groups,b['from_zone'],b['bid_ts']))
            eligible.append((keys,b['win' if g=='win' else 'completed']))
        t0=[]
        for k in test_k if split=='validation' else (selected,):
            total=loss=brier=0.;bins=defaultdict(lambda:[0,0.,0.])
            zero=solid=0
            for key_,y in eligible:
                support=model['stats'][g].get(key_[-1],(0,0))[0]
                zero+=not support;solid+=support>=20
                p=max(1e-6,min(1-1e-6,conditional(key_,model['stats'][g],k)))
                loss-=math.log(p if y else 1-p);brier+=(y-p)**2;total+=y
                a=bins[int(p*10)];a[0]+=1;a[1]+=p;a[2]+=y
            n=len(eligible)
            row=dict(task=g,split=split,k=k,n=n,base_rate=total/n,log_loss=loss/n,brier=brier/n,
               ece=sum(abs(p-y) for _,p,y in bins.values())/n,
               zero_support=zero/n,support_20=solid/n)
            trials.append(row);t0.append((row['log_loss'],k))
            if split=='test':
                cal.extend(dict(task=g,bucket=i,n=j,forecast=p/j,observed=y/j) for i,(j,p,y) in sorted(bins.items()))
        if split=='validation':
            selected=min(t0)[1]
            model.setdefault('smoothing',{})[g]=selected
write(OUT/'auction_validation.csv',trials)
write(OUT/'auction_reliability.csv',cal)
dump(WORK/'calibrated.json',model)
print('Validation shrinkage',model['smoothing'],flush=True)
