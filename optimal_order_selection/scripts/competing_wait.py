"""Sensitivity: explicit competitive exits during the next-exposure episode."""
from collections import Counter
import csv
from common import WORK,VALID,table

# Use last observed second as conservative effective exit time. Gaps and
# end-of-observation are right-censored; movement/busy/market changes compete.
endings={k:Counter() for k in ('suitable','exit','censor')}
with (WORK/'wait_episodes.csv').open(newline='') as f:
    for r in csv.DictReader(f):
        if int(r['start'])<VALID:continue
        t=int(r['right'])
        kind=('suitable' if r['event']=='1' else
              'exit' if r['reason'] in ('zone_change','market_change','busy') else 'censor')
        endings[kind if t<=600 else 'censor'][min(t,600)]+=1
risk=sum(sum(x.values()) for x in endings.values())
S=KM=1.;a=b=0.
tab=[]
for t in range(601):
    d,e,c=(endings[k][t] for k in ('suitable','exit','censor'))
    if risk:
        a+=S*d/risk;b+=S*e/risk
        S*=1-(d+e)/risk
        KM*=1-d/risk
    if t%5==0:
        tab.append(dict(seconds=t,at_risk=risk,suitable_AJ=a,competing_exit_AJ=b,
            no_event_AJ=S,suitable_KM_singles=1-KM))
    risk-=d+e+c
table('competing_wait.csv',tab)
print('Competing risks at 60 s:',next(r for r in tab if r['seconds']==60),flush=True)
