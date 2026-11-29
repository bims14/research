"""As-of earning and reaction histories for notification prediction."""
from bisect import bisect_left
from collections import defaultdict, deque
from heapq import heappop, heappush
from statistics import mean
from common import WORK, db, write_csv, write_json
from models import BINS, NOTICE_FIELDS, fit, metric, predict, VALID_END, TEST_END, EMBARGO
from stats import Contrast, paired
import json
import math

c=db()
history=defaultdict(lambda:([],[0]))
for sid,t,g in c.execute('SELECT shift_id,done_ts,bid_price FROM completed_rides ORDER BY shift_id,done_ts,bid_id'):
    times,earnings=history[sid]
    times.append(t);earnings.append(earnings[-1]+g)
c.execute('DROP TABLE IF EXISTS temp.notice_dynamic')
c.execute('CREATE TEMP TABLE notice_dynamic(id INT,gross_so_far INT,recent_decisions INT,recent_accepts INT)')
source=c.execute("""SELECT notice_id,driver_id,shift_id,sent_ts,reaction_ts,status FROM notice_features
 WHERE sent_ts BETWEEN shift_start AND shift_end ORDER BY driver_id,sent_ts,notice_id""")
def add():
    driver=None;pending=[];previous=deque(); accepts=0
    for nid,d,sid,t,reaction,status in source:
        if d!=driver:
            driver=d;pending=[];previous=deque();accepts=0
        while pending and pending[0][0]<t:
            when,flag=heappop(pending)
            previous.append((when,flag));accepts+=flag
        while previous and previous[0][0]<t-300:
            _,flag=previous.popleft();accepts-=flag
        ts,earned=history.get(sid,([], [0]))
        yield nid,earned[bisect_left(ts,t)],len(previous),accepts
        if reaction is not None:
            heappush(pending,(reaction,int(status=='accept')))
c.executemany('INSERT INTO notice_dynamic VALUES (?,?,?,?)',add())
c.execute('CREATE UNIQUE INDEX temp.notice_dynamic_id ON notice_dynamic(id)')
BINS.update(gross_so_far=[100,300,500,1000,1800],recent_decisions=[1,2,3,5,8],recent_accepts=[1,2,3])
q="""SELECT n.price,n.pickup_m AS pickup,n.wave,n.recent,n.hour,n.driver_zone AS zone,n.sent_ts-n.shift_start AS elapsed,
 n.pressure,n.driver_id AS driver,coalesce(n.linked_completed,0) AS y,
 d.gross_so_far,d.recent_decisions,d.recent_accepts,n.engaged,n.day
FROM notice_features n JOIN notice_dynamic d ON d.id=n.notice_id
WHERE n.sent_ts>=? AND n.sent_ts<? AND n.sent_ts BETWEEN n.shift_start AND n.shift_end"""
f=NOTICE_FIELDS+['gross_so_far','recent_decisions','recent_accepts']
model=fit(q,f,'notice_dynamic',c)
metrics,bins=metric('notice_dynamic',model,q,c)
base=json.loads((WORK/'models.json').read_text())['notice_market']
effects=[]
rates=defaultdict(lambda:[0,0,0])
strata=Contrast()
for row in c.execute(q,(VALID_END,TEST_END-EMBARGO)):
    y=row['y']
    pz=predict(model,row)
    p=predict(base,row)
    ll=lambda x:-math.log(x if y else 1-x)
    effects.append((row['driver'],ll(pz)-ll(p)))
    for dimension in ('gross_so_far','elapsed','recent_decisions','recent_accepts','wave','hour','pickup','price','zone'):
        v=row[dimension]
        if v is None: continue
        levels=BINS.get(dimension)
        bucket=sum(v>=x for x in levels) if levels else v
        g=rates[(dimension,bucket)];g[0]+=1;g[1]+=row['engaged'];g[2]+=y
    gr=row['gross_so_far']
    if gr==0 or gr>=500:
        strata.add(row['driver'],(row['driver'],row['hour']//6,row['wave'],row['elapsed']//1800),
                   gr>=500,row['engaged'])
write_csv('notice_context.csv',[dict(dimension=d,bin=b,n=v[0],reaction_rate=v[1]/v[0],completion_rate=v[2]/v[0]) for (d,b),v in rates.items()])
write_json('notice_dynamic.json',dict(model=metrics,calibration=bins,loss_comparison=paired(effects),
    earnings_reaction_association=strata.estimate(min_per_arm=3)[0],
    bin_edges={k:v for k,v in BINS.items() if k in ['gross_so_far','elapsed','recent_decisions','recent_accepts','wave','pickup','price']}),WORK)
print('notice dynamics',metrics, 'difference:',paired(effects),flush=True)
