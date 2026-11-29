"""Chronological arrival likelihoods, censored waiting and empirical mark kernels."""
from collections import Counter,defaultdict
import csv
import math
import random
from statistics import mean,median
from common import DAY,TRAIN,VALID,WORK,DATA,csvrows,dump,paired,table

# Time is measured at the left endpoint of each at-risk observation interval.
# Sufficient statistics: exposure seconds, all arrivals, suitable arrivals,
# intervals with any arrival, intervals with any suitable arrival, intervals.
def collection():return defaultdict(lambda:[0,0,0,0,0,0])
def keys(z,b,m):return ['*',str(z),f'{z}|{b}',f'{z}|{b}|{m}']
def fit_rate(tables,z,b,m,level):
    ix=keys(z,b,m)
    base=tables[ix[0]]
    prev=[base[j]/base[0] for j in range(1,5)]
    for i,key in enumerate(ix[1:level+1],1):
        t=tables[key]; k=(300,1200,2700)[i-1]
        prev=[(t[j]+k*prev[j-1])/(t[0]+k) for j in range(1,5)]
    return [max(1e-10,p) for p in prev]

def batch(name):
    with (WORK/name).open(newline='') as f:
        r=csv.reader(f);next(r)
        yield from r

def introw(r):return [int(x) for x in r]
rates=collection()
for raw in batch('arrival_intervals.csv'):
    sid,d,t,z,b,m,dt,k,l=introw(raw)
    if t>=TRAIN:continue
    for key in keys(z,b,m):
        e=rates[key]
        for i,k0 in enumerate((dt,k,l,k>0,l>0,1)):e[i]+=k0
print('Arrival rates fitted',flush=True)
evaluation=defaultdict(lambda:[0.]*9)
disp=defaultdict(lambda:[0.,0,0])
cache={}
recent={}
gaps=[]
for raw in batch('arrival_intervals.csv'):
    sid,d,t,z,b,m,dt,k,l=introw(raw)
    old=recent.get(sid)
    last=old[1] if old and old[0]==t else None
    if t>=VALID and k and last is not None and last<t+dt:gaps.append(t+dt-last)
    recent[sid]=(t+dt,t+dt if k else last)
    if t<TRAIN:continue
    split='test' if t>=VALID else 'validation'
    for level,kind in ((0,'homogeneous'),(2,'NHPP_zone_clock'),(3,'NHPP_zone_clock_market')):
        key=level,z,b,m
        if key not in cache:cache[key]=fit_rate(rates,z,b,m,level)
        la,suitable,_,_=cache[key]
        mu=dt*la
        f=evaluation[split,kind]
        for i,x in enumerate((1,k,mu,mu-k*math.log(mu)+math.lgamma(k+1),(k-mu)**2/mu,
                             (k>=2),1-math.exp(-mu)*(1+mu),
                             (l>0),1-math.exp(-dt*suitable))):f[i]+=x
        if kind=='NHPP_zone_clock_market' and split=='test':
            g=disp[d];g[0]+=(k-mu)**2-mu;g[1]+=1;g[2]+=mu
process=[]
for (part,kind),a in sorted(evaluation.items()):
    nn,k,p,nll,pearson,multi,pmulti,events,p_events=a
    process.append(dict(split=part,model=kind,intervals=int(nn),observed_arrivals=int(k),predicted_arrivals=p,
        nll_per_interval=nll/nn,pearson_per_interval=pearson/nn,
        observed_multi_share=multi/nn,predicted_multi_share=pmulti/nn,
        observed_suitable_event_share=events/nn,predicted_suitable_event_share=p_events/nn))
table('arrival_validation.csv',process)
tot=sum(g[1] for g in disp.values())
sum_mu=sum(g[2] for g in disp.values())
infl=sum(g[0] for g in disp.values())/sum_mu
se=math.sqrt(len(disp)/(len(disp)-1)*sum((a-infl*c)**2 for a,_,c in disp.values()))/sum_mu
dispersion=dict(drivers=len(disp),intervals=tot,scale=infl,low95=infl-1.96*se,high95=infl+1.96*se,
                interpretation='excess Pearson raw variance as a ratio to model expected count')

# Recursive risk estimates using an exact second grid up to 600s. A first
# candidate is interval censored; two bounds bracket detection convention.
LIMIT=600
BINS=(0,15,30,60,120,180,300,600)
def survival_store():return defaultdict(lambda:[Counter(),Counter()])
def aggregate_episode(store,z,b,m,lo,hi,e,bound):
    age=min(LIMIT,hi if not e or bound=='right' else max(1,lo+1))
    event=int(e and (hi if bound=='right' else max(1,lo+1))<=LIMIT)
    for key in keys(z,b,m):
        store[key][event][age]+=1
def process_store(store):
    out={}
    for key,(cen,done) in store.items():
        n=sum(cen.values())+sum(done.values())
        surv=keep=1.
        sm=[1.]; gm=[1.]
        for t in range(1,LIMIT+1):
            if n:
                surv*=1-done[t]/n
                keep*=1-cen[t]/max(1,n-done[t])
            sm.append(surv);gm.append(keep)
            n-=cen[t]+done[t]
        out[key]=(sm,gm,sum(cen.values())+sum(done.values()))
    return out

def shrink_surv(store,z,b,m,h,k=200,level=3):
    these=keys(z,b,m)
    sd,gd,_=store['*']; s,g=sd[h],gd[h]
    for key in these[1:level+1]:
        if key not in store:continue
        sg,gg,n=store[key]
        a=max(1,n)/(max(1,n)+k)
        s=(1-a)*s+a*sg[h]
        g=(1-a)*g+a*gg[h]
    return s,max(.05,g)

def ep_rows():
    for r in batch('wait_episodes.csv'):
        *first,reason=r
        yield (*introw(first),reason)
train=survival_store()
train_left=survival_store()
test=survival_store()
test_left=survival_store()
events=Counter()
for sid,d,t,z,b,m,lo,hi,e,reason in ep_rows():
    fold='train' if t<TRAIN else 'validation' if t<VALID else 'test'
    events[fold,reason]+=1
    if fold=='train':
        aggregate_episode(train,z,b,m,lo,hi,e,'right')
        aggregate_episode(train_left,z,b,m,lo,hi,e,'left')
    elif fold=='test':
        aggregate_episode(test,z,b,m,lo,hi,e,'right')
        aggregate_episode(test_left,z,b,m,lo,hi,e,'left')
trained=process_store(train)
trained_left=process_store(train_left)
tested=process_store(test)
tested_left=process_store(test_left)
print('Survival baselines fitted',flush=True)
eval_surv=defaultdict(lambda:[0.,0.,0,0.])
pcache={}
for sid,d,t,z,b,m,lo,hi,e,reason in ep_rows():
    if t<TRAIN:continue
    fold='validation' if t<VALID else 'test'
    for h in (30,60,120,300):
        if e and hi<=h:
            tau=max(0,hi-1); y=0.
        elif hi>=h:
            tau=h; y=1.
        else:continue
        _,g=shrink_surv(trained,z,b,m,tau)
        pc=1/g
        key=z,b,m,h
        if key not in pcache:
            rh=fit_rate(rates,z,b,m,0)[1]
            rn=fit_rate(rates,z,b,m,3)[1]
            p=shrink_surv(trained,z,b,m,h)[0]
            pcache[key]=math.exp(-rh*h),math.exp(-rn*h),p,shrink_surv(trained_left,z,b,m,h)[0]
        for model,p in zip(('poisson_homogeneous','NHPP_exponential','piecewise_censored','piecewise_left_endpoint'),pcache[key]):
            a=eval_surv[(fold,model,h)]
            a[0]+=pc*(y-p)**2; a[1]+=pc;a[2]+=1;a[3]+=pc*(1-p)
surv=[]
for (fold,k,h),(sq,w,n,pr) in sorted(eval_surv.items()):
    surv.append(dict(split=fold,model=k,horizon_s=h,known_outcomes=int(n),ipcw_weight=w,brier=sq/w,predicted_event=pr/w))
table('waiting_validation.csv',surv)
survcurve=[]
for h in range(0,601,5):
    rt,_,_=tested['*'];lf,_,_=tested_left['*']
    survcurve.append(dict(seconds=h,test_upper_wait_survival=rt[h],test_lower_wait_survival=lf[h],
        train_piecewise=trained['*'][0][h],train_homogeneous=math.exp(-fit_rate(rates,0,0,0,0)[1]*h)))
table('wait_survival.csv',survcurve)

# Uniform candidate subsample from the streaming extractor; bounded reservoirs
# for value iteration and honest candidate-feature forecast diagnostics.
rng=random.Random(985413)
cap=28
marks=defaultdict(list)
mcount=Counter()
mstats=defaultdict(lambda:[0.,0.,0.,0.])
def addmark(key,rec):
    mcount[key]+=1
    if len(marks[key])<cap:marks[key].append(rec)
    else:
        j=rng.randrange(mcount[key])
        if j<cap:marks[key][j]=rec
for r in batch('arrival_marks.csv'):
    sid,d,t,z,b,m,oid,price,pickup,ride,ride_m,fr,to,age=introw(r)
    if t>=TRAIN:continue
    rec=(price,pickup,ride,ride_m,str(fr),str(to),age)
    for key in keys(z,b,m):
        addmark(key,rec)
        k=mstats[key];k[0]+=1;k[1]+=price;k[2]+=pickup;k[3]+=ride
summary=defaultdict(lambda:[0,0.,0.,0.,0.,0.,0.])
for r in batch('arrival_marks.csv'):
    sid,d,t,z,b,m,oid,price,pickup,ride,ride_m,fr,to,age=introw(r)
    if t<VALID:continue
    for model,key in (('global','*'),('conditional',f'{z}|{b}|{m}')):
        g=mstats[key]
        g0=mstats['*']
        source=mstats[f'{z}|{b}'] if mstats[f'{z}|{b}'][0]>=30 else g0
        parent=[source[k]/source[0] for k in range(1,4)]
        mu=[(g[k]+80*parent[k-1])/(g[0]+80) for k in range(1,4)] if model!='global' else [g0[k]/g0[0] for k in range(1,4)]
        x=summary[model]
        x[0]+=1;x[1]+=abs(price-mu[0]);x[2]+=abs(pickup-mu[1]);x[3]+=abs(ride-mu[2])
        x[4]+=price;x[5]+=pickup;x[6]+=ride
markrows=[]
for k,(n,ep,ed,et,p,d,t) in sorted(summary.items()):
    markrows.append(dict(model=k,test_marks=n,mae_price_rub=ep/n,mae_pickup_m=ed/n,mae_trip_s=et/n,
                         observed_price=p/n,observed_pickup=d/n,observed_trip_s=t/n))
table('mark_validation.csv',markrows)
markcontexts=[]
for key,c in sorted(mstats.items()):
    if key.count('|')==2 and c[0]>=30:
        markcontexts.append(dict(context=key,n=int(c[0]),price_mean=c[1]/c[0],pickup_mean_m=c[2]/c[0],trip_mean_s=c[3]/c[0],
                            price_p25=sorted(x[0] for x in marks[key])[len(marks[key])//4],
                            price_p75=sorted(x[0] for x in marks[key])[len(marks[key])*3//4]))
table('mark_contexts.csv',markcontexts)
# Return actual snapshot-detection distributions rather than latent arrival times.
def q(values):
    if not values:return {}
    values=sorted(values)
    return dict(n=len(values),p10=values[len(values)//10],p50=values[len(values)//2],p90=values[len(values)*9//10])
with (DATA/'zone_distances.csv').open(newline='') as f:
    zones={int(row['zone_a']) for row in csv.DictReader(f) if row['zone_a'].isdigit()}
kernels={}
for z in zones:
    for b in range(6):
        for m in (-1,0,1,2):
            nest=keys(z,b,m)
            key=nest[-1]
            source=next((k for k in reversed(nest) if mcount[k]>=20),'*')
            ra=fit_rate(rates,z,b,m,3)
            kernels[key]=dict(lambda_offer=ra[0],lambda_good=ra[1],lambda_epoch=ra[2],
                 probability_good_60=1-shrink_surv(trained,z,b,m,60)[0],
                 survival_good=[shrink_surv(trained,z,b,m,h)[0] for h in (30,60,120,180,300,600)],
                 marks=marks[source],mark_support=mcount[source],risk_seconds=rates[key][0])
dump('arrival_kernel.json',kernels,WORK)
results=dict(extraction={r['metric']:int(r['value']) for r in csvrows('arrival_extraction.csv')},dispersion=dispersion,
    positive_all_arrival_gaps=q(gaps),episodes=[dict(split=k[0],reason=k[1],count=v) for k,v in sorted(events.items())],
    test_km_60=1-tested['*'][0][60],test_km_60_left=1-tested_left['*'][0][60],
    test_median_s=next((row['seconds'] for row in survcurve if row['test_upper_wait_survival']<=.5),None),
    fit_global_rate_offer_min=60*rates['*'][1]/rates['*'][0],fit_global_rate_good_min=60*rates['*'][2]/rates['*'][0],
    valuation_warning='Observation of an order is interval censored; fit refers to first detected exposure in a free proxy episode.')
dump('arrival_results.json',results)
print('Arrivals:',results,flush=True)
