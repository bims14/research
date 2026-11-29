"""Held-out serial residuals, PIT and inter-batch durations."""
import csv
import json
import math
import random
from collections import Counter,defaultdict
from common import VALID,WORK,dump,table

rates=json.loads((WORK/'arrival_kernel.json').read_text())
counts=Counter()
gaps=Counter()
by=defaultdict(lambda:[0.]*6)
prev={}
rng=random.Random(912)
with (WORK/'arrival_intervals.csv').open(newline='') as f:
    rd=csv.reader(f);next(rd)
    for row in rd:
        sid,d,t,z,b,m,dt,k,good=map(int,row)
        if t<VALID:continue
        ctx=(z,b,m)
        lam=dt*rates['|'.join(map(str,ctx))]['lambda_offer']
        raw=(k-lam)/math.sqrt(lam)
        offset=prev.get(sid)
        event=None
        if offset and offset[0]==t and offset[1]==ctx:
            x=offset[2]
            a=by[d]
            for j,v in enumerate((1,x,raw,x*x,raw*raw,x*raw)):a[j]+=v
            event=offset[3]
        if k and event is not None:
            gaps[t+dt-event]+=1
        prev[sid]=(t+dt,ctx,raw,t+dt if k else event)
        # Randomized PIT for the interval count, not an arrival-time PIT.
        p=math.exp(-lam); cum=0.
        for j in range(1,k+1):
            cum+=p;p*=lam/j
        q=min(1.,cum+p*rng.random())
        counts[min(19,int(q*20))]+=1
def corr(v):
    n,x,y,xx,yy,xy=v
    return (xy-x*y/n)/math.sqrt((xx-x*x/n)*(yy-y*y/n))
total=[sum(x[k] for x in by.values()) for k in range(6)]
value=corr(total)
leave=[corr([p-q for p,q in zip(total,v)]) for v in by.values()]
mean=sum(leave)/len(leave)
se=math.sqrt((len(leave)-1)/len(leave)*sum((x-mean)**2 for x in leave))
table('interarrival_empirical.csv',[dict(seconds=t,n=n) for t,n in sorted(gaps.items())])
table('count_pit.csv',[dict(low=k/20,high=(k+1)/20,observed=n,expected=sum(counts.values())/20) for k,n in sorted(counts.items())])
dump('serial_diagnostics.json',dict(residual_correlation=value,low95=value-1.96*se,high95=value+1.96*se,
    continuous_pairs=total[0],drivers=len(by),pit_counts=dict(counts),
    gap_obs=sum(gaps.values()),definition='Adjacent only, same zone/market band and continuous observation'))
print('Neighbor residual autocorrelation',value, '95% SE',se,flush=True)
