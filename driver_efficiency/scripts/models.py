"""Leakage-controlled categorical log-odds models, day splits and calibration."""
from bisect import bisect_right
from collections import defaultdict, Counter
import math
from statistics import median
from common import WORK, db, write_csv, write_json

TRAIN_END=14*86400
VALID_END=17*86400
TEST_END=21*86400
EMBARGO=6*3600
BINS={
 'price': [100,200,350,500,800,1200], 'pickup':[500,1000,2000,3000,5000,8000],
 'duration':[180,360,600,900,1500,2400], 'age':[5,15,30,60,120,180],
 'pressure':[.2,.4,.7,1,2,4], 'premium':[-.10,-.001,.001,.05,.10,.20,.40],
 'wave':[2,3,4,5], 'recent':[1,2,3,5,10], 'elapsed':[900,1800,3600,7200,14400],
}
BID_FIELDS=['price','pickup','duration','age','pressure','premium','hour','source','zone']
NOTICE_FIELDS=['price','pickup','wave','recent','hour','zone','elapsed','pressure']

def category(name,val):
    if val is None or val=='':
        return '?'
    if name in BINS:
        return str(bisect_right(BINS[name],float(val)))
    if name=='hour':
        return str(int(val)//4)
    return str(val)

def clamp(p):
    return max(1e-6,min(1-1e-6,p))

def sigmoid(x):
    return 1/(1+math.exp(-max(-35,min(35,x))))

def logit(p):
    p=clamp(p)
    return math.log(p/(1-p))

def labeled(row, task):
    return row['y']

def fit(query, fields, task, c):
    tables={f:defaultdict(lambda:[0,0]) for f in fields}
    n,y=0,0
    for r in c.execute(query,(0,TRAIN_END-EMBARGO)):
        outcome=labeled(r,task)
        n+=1; y+=outcome
        for f in fields:
            k=category(f,r[f])
            g=tables[f][k]
            g[0]+=1; g[1]+=outcome
    p=(y+1)/(n+2)
    base=logit(p)
    vals={f:{k:logit((a[1]+(140 if f=='driver' else 80)*p)/(a[0]+(140 if f=='driver' else 80)))-base
             for k,a in x.items()} for f,x in tables.items()}
    model={'base':base,'features':vals,'scale':.65,'calibration':[0,1], 'train_n':n}
    calib=defaultdict(lambda:[0,0])
    for r in c.execute(query,(TRAIN_END,VALID_END-EMBARGO)):
        raw=round(raw_score(model,r),2)
        calib[raw][0]+=1; calib[raw][1]+=r['y']
    a,b=0.,1.
    for _ in range(20):
        ga,gb,haa,hab,hbb=0.,0.,.01,0.,.01
        for x,(n,y) in calib.items():
            p=sigmoid(a+b*x)
            h=n*p*(1-p)
            g=y-n*p
            ga+=g; gb+=g*x; haa+=h; hab+=h*x; hbb+=h*x*x
        det=haa*hbb-hab*hab
        da=(hbb*ga-hab*gb)/det
        db=(haa*gb-hab*ga)/det
        a+=max(-1.,min(1.,da)); b+=max(-1.,min(1.,db))
        if abs(da)+abs(db)<1e-7: break
    model.update(calibration=[a,b], validation_n=sum(g[0] for g in calib.values()))
    return model

def raw_score(model,row):
    return model['base']+model['scale']*sum(table.get(category(f,row[f]),0) for f,table in model['features'].items())

def predict(model,row):
    a,b=model['calibration']
    return clamp(sigmoid(a+b*raw_score(model,row)))

def metric(name, model, query, c):
    curves=defaultdict(lambda:[0,0])
    bins=[[0,0.,0] for _ in range(10)]
    n=y=0; ll=bs=0
    for r in c.execute(query,(VALID_END,TEST_END-EMBARGO)):
        p=predict(model,r); v=r['y']
        n+=1; y+=v
        ll-=math.log(p if v else 1-p)
        bs+=(p-v)**2
        z=bins[min(9,int(p*10))]
        z[0]+=1; z[1]+=p; z[2]+=v
        z=curves[round(p,5)]
        z[0]+=1; z[1]+=v
    if not n: return None
    sofar=positive=ap=0
    for _,(s,yes) in sorted(curves.items(),reverse=True):
        sofar+=s; positive+=yes
        if y: ap+=yes/y*positive/sofar
    out=dict(model=name,train_n=model['train_n'],validation_n=model['validation_n'],test_n=n,
             positive_rate=y/n, log_loss=ll/n,brier=bs/n,pr_auc=ap,
             ece=sum(abs(p-v) for _,p,v in bins)/n)
    return out,bins

BID_WIN = """
SELECT bid_price AS price,pickup_m AS pickup,trip_duration_s AS duration,age_s AS age,
 pressure,premium_pct AS premium,hour,source,from_zone AS zone,driver_id AS driver,win AS y
FROM bid_features
WHERE bid_ts>=? AND bid_ts<? AND in_shift=1 AND created_ts IS NOT NULL AND age_s>=0
 AND bid_price>0 AND pickup_m>=0 AND trip_duration_s>0
"""
BID_COMPLETE=BID_WIN.replace('win AS y','completed AS y')+' AND win=1'
NOTICE = '''
SELECT price,pickup_m AS pickup,wave,recent,hour,driver_zone AS zone,sent_ts-shift_start AS elapsed,
 pressure,driver_id AS driver,coalesce(linked_completed,0) AS y
FROM notice_features WHERE sent_ts>=? AND sent_ts<? AND sent_ts BETWEEN shift_start AND shift_end
'''
ZONE_TRAIN='''
SELECT to_zone,from_zone,(done_ts/3600)%24 h,done_ts,driver_id,bid_price,
 future_15,future_30,future_60,next_accept-done_ts AS wait
FROM ride_choice WHERE done_ts>=? AND done_ts<?
'''

def zone_value(c):
    # Fit on completed arrivals. Within-shift future windows are censored.
    tables=[defaultdict(lambda:[0,0.]) for _ in range(3)]
    byzone=[defaultdict(lambda:[0,0.]) for _ in range(3)]
    overall=[[0,0.] for _ in range(3)]
    wait=defaultdict(lambda:[0,0.])
    transition=defaultdict(Counter)
    rewards=defaultdict(lambda:[0,0.])
    for r in c.execute(ZONE_TRAIN,(0,TRAIN_END-3600)):
        z=r['to_zone']; h=r['h']//4
        for j,m in enumerate((15,30,60)):
            v=r['future_'+str(m)]
            if v is not None:
                for dest in (overall[j],byzone[j][z],tables[j][(z,h)]):
                    dest[0]+=1; dest[1]+=v
        if r['wait'] is not None and r['wait']>=0:
            cell=wait[(z,h)];cell[0]+=1;cell[1]+=min(r['wait'],3600)
        source=r['from_zone']
        if source and z:
            transition[source][z]+=1
            rewards[source][0]+=1
            rewards[source][1]+=r['bid_price']
    means=[y/n for n,y in overall]
    stats={}
    for j,mins in enumerate((15,30,60)):
        avg=means[j]
        stats[str(mins)]={}
        for z,h in tables[j]:
            n,zsum=byzone[j][z]
            prior=(zsum+50*avg)/(n+50)
            n,s=tables[j][(z,h)]
            stats[str(mins)][f'{z}|{h}']=(s+80*prior)/(n+80)
    # Embedded observed ride-chain benchmark (destination of next executed trip
    # approximated from next pickup-zone transition). No duration model.
    all_z=sorted(transition)
    zero={z:0. for z in all_z}
    markov=zero
    for _ in range(2):
        markov={z:sum(n*markov.get(j,0) for j,n in transition[z].items())/sum(transition[z].values())+
                  rewards[z][1]/rewards[z][0] for z in all_z}
    test={}
    comps=defaultdict(lambda: [0,0.,0.])
    for r in c.execute(ZONE_TRAIN,(VALID_END,TEST_END-3600)):
        for j,mins in enumerate((15,30,60)):
            y=r['future_'+str(mins)]
            if y is None: continue
            base=means[j]
            prediction=stats[str(mins)].get(f"{r['to_zone']}|{r['h']//4}",base)
            for name,value in [('global',base),('zone_hour',prediction)]:
                g=comps[(str(mins),name)]
                g[0]+=1; g[1]+=abs(y-value);g[2]+=(y-value)**2
    out={'global':dict(zip(('15','30','60'),means)), 'zone_hour':stats, 'markov_2_rides':markov,
         'wait_s':{f'{z}|{h}':(s+40*300)/(n+40) for (z,h),(n,s) in wait.items()}}
    rows=[dict(horizon_min=int(m),model=k,n=n,mae=ae/n,rmse=math.sqrt(se/n)) for (m,k),(n,ae,se) in comps.items()]
    return out,rows

if __name__=='__main__':
    c=db()
    specs=[('win_intercept',BID_WIN,[]),('win_price_pickup',BID_WIN,['price','pickup','premium']),
           ('win_market',BID_WIN,BID_FIELDS),('win_personal',BID_WIN,BID_FIELDS+['driver']),
           ('completion_intercept',BID_COMPLETE,[]),('completion_market',BID_COMPLETE,BID_FIELDS),
           ('notice_intercept',NOTICE,[]),('notice_market',NOTICE,NOTICE_FIELDS),
           ('notice_personal',NOTICE,NOTICE_FIELDS+['driver'])]
    fitted={}; comparison=[]; calibration={}
    for name,q,f in specs:
        fitted[name]=model=fit(q,f,name,c)
        stats,bins=metric(name,model,q,c)
        comparison.append(stats)
        calibration[name]=bins
        print(name,stats,flush=True)
    fitted['bins']=BINS
    fitted['zone_value'],zone=zone_value(c)
    tests=c.execute('SELECT bid_price FROM completed_rides WHERE done_ts>=? AND done_ts<?',(VALID_END,TEST_END))
    vals=[r[0] for r in tests if r[0] is not None]
    hist=median(r[0] for r in c.execute('SELECT bid_price FROM completed_rides WHERE done_ts<? AND bid_price IS NOT NULL',(TRAIN_END,)))
    price_eval=[dict(model='Global median',n=len(vals),mae=sum(abs(v-hist) for v in vals)/len(vals)),
                dict(model='Bid price (definition of reconstructed payout)',n=len(vals),mae=0.)]
    write_json('models.json',fitted,WORK)
    write_json('model_metrics.json',dict(classification=comparison,calibration=calibration,zone=zone,payout=price_eval),WORK)
    write_csv('probability_metrics.csv',comparison)
    write_csv('zone_forecast_metrics.csv',zone)
