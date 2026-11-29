"""Reconstruct a particular shift; the dated byte index avoids full feed scans."""
import argparse
import csv
import json
from common import WORK, DATA, db, stamp, ts

ap=argparse.ArgumentParser()
ap.add_argument('shift_id',type=int)
args=ap.parse_args()
c=db()
s=c.execute('SELECT * FROM shifts WHERE shift_id=?',(args.shift_id,)).fetchone()
if s is None: ap.error('shift does not exist')
driver,start,end=s['driver_id'],s['shift_start'],s['shift_end']
events=[]
def add(t,kind,**kw):
    if t is not None:
        events.append(dict(time=stamp(t),elapsed_s=t-start,kind=kind,**kw))
add(start,'shift_start',driver_id=driver)
add(end,'shift_end')
prior=set()
zone=None
index={int(d)-1:int(p) for d,p,n in csv.reader((WORK/'feed_index.csv').open()) if d.isdigit()}
end_key=stamp(end).encode()
shift_key=str(args.shift_id).encode()
with (DATA/'feed_snapshots.csv').open('rb') as f:
    f.seek(index.get(start//86400,0))
    for b in f:
        parts=b.rstrip(b'\r\n').split(b',')
        if shift_key!=parts[0]:
            # Compare the date/time lexically before expensive object parsing.
            if parts[2]>end_key: break
            continue
        _,d,t,z,r,ids,pickups=(p.decode() for p in parts)
        t=ts(t)
        if int(d)!=driver or not start<=t<=end: continue
        offers=[int(x) for x in ids.split(';') if x]
        distances=[int(x) for x in pickups.split(';') if x]
        if z!=zone: add(t,'zone_observation',zone=z);zone=z
        add(t,'feed_snapshot',zone=z,radius_m=int(r),order_ids=offers,pickup_m=distances)
        visible=set(offers)
        # First appearance in the observed feed, not platform creation/read time.
        for order in sorted(visible-prior):
            add(t,'observed_available',order_id=order)
            if (o:=c.execute('SELECT cancel_ts FROM orders WHERE order_id=?',(order,)).fetchone()) and o[0] is not None and t<=o[0]<=end:
                add(o[0],'market_cancel',order_id=order)
        prior=visible
for n in c.execute('SELECT * FROM smart_notifications WHERE shift_id=? AND driver_id=? ORDER BY sent_ts',(args.shift_id,driver)):
    add(n['sent_ts'],'notification',order_id=n['order_id'],price=n['price'],pickup_m=n['pickup_m'],wave=n['wave'])
    add(n['reaction_ts'],'notification_reaction',order_id=n['order_id'],status=n['status'])
for r in c.execute('SELECT * FROM bid_features WHERE shift_id=? AND driver_id=? ORDER BY bid_ts',(args.shift_id,driver)):
    order=r['order_id']
    add(r['bid_ts'],'bid',order_id=order,price=r['bid_price'],source=r['source'],
        outcome_without_event_time=r['outcome'] if r['accept_ts'] is None else None)
    if r['win']:
        add(r['accept_ts'],'win',order_id=order)
        if r['completed'] and r['pickup_s'] is not None and r['pickup_s']<=r['done_ts']-r['accept_ts']:
            add(r['accept_ts']+r['pickup_s'],'estimated_pickup',order_id=order,estimated=True)
    if r['completed']:
        add(r['done_ts'],'trip_complete',order_id=order,revenue=r['bid_price'],after_shift=r['done_ts']>end)
gross=0
cancels=set()
for event in sorted(events,key=lambda x:x['elapsed_s']):
    if event['kind']=='market_cancel':
        if event['order_id'] in cancels: continue
        cancels.add(event['order_id'])
    if event['kind']=='trip_complete' and not event['after_shift']:
        gross+=event['revenue']
    event['cumulative_revenue_during_shift']=gross
    print(json.dumps(event,ensure_ascii=False))
