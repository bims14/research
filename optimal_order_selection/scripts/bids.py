"""Refit calibration on validation only and measure overlap on first exposures."""
from bisect import bisect_left,bisect_right
from collections import Counter,defaultdict
import csv
import json
import math
from statistics import median
from common import DAY,TRAIN,VALID,END,PRIOR,WORK,connect,dump,table

c=connect()
old=json.loads((PRIOR/'models.json').read_text())
bins=old['bins']
def category(key,value):
    if value is None:return '?'
    if key in bins:return str(bisect_right(bins[key],value))
    if key=='hour':return str(value//4)
    return str(value)
def raw(model,row):
    return model['base']+model['scale']*sum(table.get(category(k,row[k]),0.) for k,table in model['features'].items())
def clamp(p):return max(1e-5,min(1-1e-5,p))
def sig(p):return 1/(1+math.exp(-max(-30,min(30,p))))
def isotonic(samples):
    order=sorted(samples)
    chunks=[]
    n=len(order)
    for offset in range(0,n,max(1,n//30)):
        g=order[offset:offset+max(1,n//30)]
        chunks.append([sum(x for x,y in g),sum(y for x,y in g),len(g)])
        while len(chunks)>1 and (chunks[-2][1]+.5)/(chunks[-2][2]+1)>(chunks[-1][1]+.5)/(chunks[-1][2]+1):
            a,b=chunks[-2:]
            chunks[-2:]=[[a[i]+b[i] for i in range(3)]]
    return [a/n for a,y,n in chunks],[(y+.5)/(n+1) for a,y,n in chunks]
def calc(curve,raw_value):
    x,y=curve
    ix=bisect_right(x,raw_value)-1
    if ix<0:return clamp(y[0])
    if ix>=len(x)-1:return clamp(y[-1])
    r=(raw_value-x[ix])/max(1e-8,x[ix+1]-x[ix])
    return clamp(y[ix]+r*(y[ix+1]-y[ix]))
QUERY="""SELECT bid_id,bid_ts,shift_id,order_id,driver_id AS driver,bid_price AS price,pickup_m AS pickup,
 trip_duration_s AS duration,age_s AS age,pressure,premium_pct AS premium,hour,source,from_zone AS zone,
 passenger_price,win,completed
 FROM bid_features
 WHERE bid_ts>=? AND bid_ts<? AND in_shift=1 AND age_s>=0 AND passenger_price>0 AND bid_price>0 AND pickup_m>=0 AND trip_duration_s>0"""

def data(lo,hi,task):
    q=QUERY+(' AND win=1' if task=='complete' else '')
    return c.execute(q,(lo,hi))

def scope(row):
    zone=int(row['zone']) if str(row['zone']).isdigit() else -1
    return '|'.join(map(str,(bisect_right([200,350,600],row['price']),
        bisect_right([500,1000,1500,3000,6000],row['pickup']),
        bisect_right([300,600,1200],row['duration']),row['hour']//4,zone)))
def coarse(row):
    zone=int(row['zone']) if str(row['zone']).isdigit() else -1
    return '|'.join(map(str,(bisect_right([200,350,600],row['price']),
        bisect_right([500,1000,1500,3000,6000],row['pickup']),
        bisect_right([300,600,1200],row['duration']),row['hour']//4)))
support=Counter()
for r in data(0,TRAIN-21600,'win'):
    if r['source']=='feed' and r['price']==r['passenger_price']:support[scope(r)]+=1
coarse_support=Counter()
for s,n in support.items():coarse_support[s.rsplit('|',1)[0]]+=n

def score_ps(pairs):
    n=len(pairs); y=sum(y for p,y in pairs)
    rel=[[0,0.,0] for _ in range(10)]
    grouped=defaultdict(lambda:[0,0])
    loss=brier=0.
    for p,v in pairs:
        p=clamp(p)
        loss-=math.log(p if v else 1-p);brier+=(p-v)**2
        k=min(9,int(p*10))
        g=rel[k];g[0]+=1;g[1]+=p;g[2]+=v
        g=grouped[round(p,5)];g[0]+=1;g[1]+=v
    tp=k=auc=0
    for p,(a,b) in sorted(grouped.items(),reverse=True):
        k+=a;tp+=b
        auc+=b/max(1,y)*tp/k
    ece=sum(abs(s-a) for n0,s,a in rel)/n
    return dict(n=n,positive=y/n,logloss=loss/n,brier=brier/n,ece=ece,pr_auc=auc),rel
chosen={}
quality=[]
calibration=[]
for task,names in (('win',['win_price_pickup','win_market']),('complete',['completion_market','completion_intercept'])):
    outcome='win' if task=='win' else 'completed'
    val_fit=list(data(TRAIN,16*DAY-21600,task))
    val_select=list(data(16*DAY,VALID-21600,task))
    val_all=[*val_fit,*val_select]
    test=list(data(VALID,END-21600,task))
    trials=[]
    for name in names:
        mdl=old[name]
        initial=[(raw(mdl,r),r[outcome]) for r in val_fit]
        curve=isotonic(initial)
        for method in ('platt_prior','isotonic'):
            pr=lambda r: calc(curve,raw(mdl,r)) if method=='isotonic' else sig(mdl['calibration'][0]+mdl['calibration'][1]*raw(mdl,r))
            # Prior Platt used days 15–17; its validation row is diagnostic only.
            # Selection compares only isotonic fitted on days 15–16.
            metrics,_=score_ps([(pr(r),r[outcome]) for r in val_select])
            quality.append(dict(task=task,feature_model=name,calibration=method,split='validation_selection',selected=False,**metrics))
            if method=='isotonic':trials.append((metrics['logloss'],name))
    _,winner=min(trials)
    for name in names:
        mdl=old[name]
        curve=isotonic([(raw(mdl,r),r[outcome]) for r in val_all])
        for method in ('platt_prior','isotonic'):
            pairs=[((calc(curve,raw(mdl,r)) if method=='isotonic' else sig(mdl['calibration'][0]+mdl['calibration'][1]*raw(mdl,r))),r[outcome]) for r in test]
            metrics,br=score_ps(pairs)
            selected=name==winner and method=='isotonic'
            quality.append(dict(task=task,feature_model=name,calibration=method,split='test',selected=selected,**metrics))
            if selected:
                chosen[task]={'model':mdl,'curve':curve,'name':name,'training_target':outcome,'test_metrics':metrics}
                for k,(n,s,y) in enumerate(br):
                    if n:calibration.append(dict(task=task,bucket=k,n=n,prediction=s/n,rate=y/n))
    print(task,winner,chosen[task]['test_metrics'],flush=True)
table('bid_probability_metrics.csv',quality)
table('bid_calibration.csv',calibration)
dump('bid_models.json',dict(bins=bins,models=chosen,support=dict(support),coarse_support=dict(coarse_support)),WORK)
# Features of non-bid candidates are observed; outcomes under hypothetical own bids are not.
bid_keys={(r['shift_id'],r['order_id']) for r in data(VALID,END,'win')}
overlap=defaultdict(lambda:[0,0,0,0,0,0.])
with (WORK/'arrival_marks.csv').open(newline='') as f:
    for z in csv.DictReader(f):
        t=int(z['t'])
        if t<VALID:continue
        key=(int(z['shift']),int(z['order']))
        row={'price':int(z['price']),'pickup':int(z['pickup']),'duration':int(z['ride_s']),'zone':int(z['from_zone']),
             'hour':t//3600%24,'age':int(z['age']),'premium':0.,'pressure':None,'source':'feed'}
        g=overlap['bid_observed' if key in bid_keys else 'no_bid_observed']
        k=scope(row);cq=coarse(row)
        g[0]+=1;g[1]+=support[k]>=20;g[2]+=coarse_support[cq]>=20;g[3]+=support[k]==0;g[4]+=coarse_support[cq]==0
        fwin=chosen['win']
        g[5]+=calc(fwin['curve'],raw(fwin['model'],row))
over=[]
for k,(n,full,coarse_n,zero,zero_c,pr) in sorted(overlap.items()):
    over.append(dict(group=k,n=n,support20_full=full/n,support20_coarse=coarse_n/n,zero_full=zero/n,
                     zero_coarse=zero_c/n,model_score_mean_no_interventional_label=pr/n))
table('bid_support.csv',over)
duration=list(c.execute("""SELECT pickup_m,pickup_s, trip_duration_s, done_ts-accept_ts-pickup_s actual
 FROM bid_features WHERE day<14 AND completed=1 AND pickup_s>=0 AND done_ts<14*86400
 AND done_ts-accept_ts>=pickup_s AND trip_duration_s>0"""))
speed=median(3.6*r[0]/r[1] for r in duration if r[0]>=200 and r[1]>=10 and 0<3.6*r[0]/r[1]<100)
factors=[]
for lo,hi in ((0,360),(360,900),(900,1200),(1200,1000000)):
    vals=[r[3]/r[2] for r in duration if lo<=r[2]<hi and .25<=r[3]/r[2]<=4.]
    factors.append([hi,median(vals),len(vals)])
bid_events=list(c.execute("""SELECT bid_ts,accept_ts,completed, win FROM bid_features
 WHERE day<14 AND in_shift=1 AND bid_ts<?""",(TRAIN-21600,)))
win_delay=median(r[1]-r[0] for r in bid_events if r[1] is not None)
dump('service_model.json',dict(pickup_speed_kmh=speed,ride_scale_by_upper_bound_sec=factors,
     win_response_delay_median=win_delay,training_duration_n=len(duration),
     loss_hold_s=15,abort_hold_s=60,observed_loss_end=False,observed_abort_end=False))
print('Support and service estimates',over,speed,factors,flush=True)
