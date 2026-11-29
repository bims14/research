"""HistoricalBehaviorPolicy only. Out-of-time metrics by shift, seed and segment."""
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import json,os
from statistics import mean
from common import *
from engine import Fitted,Simulation,MarketIndex,unit

def actual(c,idx,s,frames):
    start,end=s['shift_start'],s['shift_end'];sid=s['shift_id']
    bids=list(c.execute('SELECT * FROM bid_features WHERE shift_id=? AND bid_ts BETWEEN ? AND ? ORDER BY bid_ts,bid_id',(sid,start,end)))
    notes=list(c.execute('SELECT reaction_ts FROM smart_notifications WHERE shift_id=? AND sent_ts BETWEEN ? AND ?',(sid,start,end)))
    completed=[b for b in bids if b['completed'] and b['done_ts']<=end]
    previous=None;gaps=[];busy=[];pickup=0.
    for b in sorted((b for b in bids if b['win']),key=lambda b:b['accept_ts']):
        at=b['accept_ts']
        if at>end:continue
        if previous is not None and previous<=at:gaps.append(at-previous)
        if b['completed']:
            stop=b['done_ts']
            if b['pickup_s'] is not None and 0<=b['pickup_s']<=stop-at:
                d=b['pickup_s']
                pickup+=max(0,b['pickup_m'])/1000*(min(1,max(0,end-at)/d) if d else int(at<=end))
            if at<end:busy.append((at,min(end,stop)))
            previous=max(previous or stop,stop)
    total=0;prev=start
    for x,y in sorted(busy):
        total+=max(0,y-max(x,prev));prev=max(y,prev)
    return dict(gross=sum(b['bid_price'] for b in completed),rides=len(completed),bids=len(bids),pickup=pickup,drive=total,
        notices=len(notes),notice_reactions=sum(n[0] is not None for n in notes),
        feed_bids=sum(b['source']=='feed' for b in bids),notice_bids=sum(b['source']=='smartnotif' for b in bids),
        feed_size=mean(frames),gap=mean(gaps) if gaps else None,gap_n=len(gaps))

def run_day(task):
    day,shifts,seeds=task
    c=db()
    model=json.loads((WORK/'calibrated.json').read_text());fit=Fitted(model)
    idx=MarketIndex(c,day*DAY,max(x['shift_end'] for x in shifts),model['lookback'])
    out=[];excluded=0
    for s in shifts:
        sid=s['shift_id']
        f=[];t0=-10000000;first=None
        for t,z,r,ids in c.execute('SELECT t,zone,radius,ids FROM feed WHERE shift_id=? ORDER BY t,rowid',(sid,)):
            if t-t0<15:continue
            f.append(0 if not ids else ids.count(';')+1);t0=t
            if first is None and z in idx.zones:first=(t,z,r)
        if not first or first[0]>s['shift_start']+300 or first[2]<=0:
            excluded+=1;continue
        hist=actual(c,idx,s,f)
        starting_zone=first[1]
        common=dict(shift=sid,driver=s['driver_id'],day=day+1,band=s['shift_start']//14400%6,zone=starting_zone,
           split='validation' if day<17 else 'test',hours=(s['shift_end']-s['shift_start'])/3600)
        for seed in seeds:
            derived=int(unit(seed,sid)*2**50)
            out.append(dict(**common,seed=seed,side='historical',**hist))
            simulated=Simulation(idx,fit,s,first,derived).run()
            out.append(dict(**common,seed=seed,side='simulated',**{k:simulated[k] for k in hist}))
    c.close()
    print('replay day',day+1,'included',len(out)//(2*len(seeds)),'excluded',excluded,flush=True)
    return out,excluded

if __name__=='__main__':
    c=db()
    groups=defaultdict(list)
    for s in c.execute('SELECT s.* FROM shifts s JOIN cohort USING(shift_id) WHERE shift_start>=? ORDER BY shift_start',(TRAIN,)):
        groups[s['shift_start']//DAY].append(dict(s))
    c.close()
    # Multiple process workers keep executables isolated and limit memory.
    seeds=tuple(int(k) for k in os.getenv('V2_SEEDS','109,577,1091').split(','))
    data=[];excluded=0
    with ProcessPoolExecutor(max_workers=int(os.getenv('V2_WORKERS','3'))) as pool:
        for d,n in pool.map(run_day,((d,v,seeds) for d,v in sorted(groups.items()))):
            data.extend(d);excluded+=n
    write(OUT/'paired_replay.csv',data)
    dump(OUT/'cohort_summary.json',dict(seeds=list(seeds),initial_excluded=excluded,
        selected_shifts={x:len({y['shift'] for y in data if y['split']==x}) for x in ('validation','test')},
        drivers={x:len({y['driver'] for y in data if y['split']==x}) for x in ('validation','test')}))
