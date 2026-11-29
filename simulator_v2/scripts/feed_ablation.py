"""Isolate feed composition and cadence on the same observed search intervals."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import json
import math
import os

from common import DAY, OUT, WORK, db, rows, write
from engine import ExposureEngine, Fitted, MarketEngine, MarketIndex, unit
from model import action_keys, band, demand


def observed_shift(c, shift, zones):
    sid,start,end=shift['shift_id'],shift['shift_start'],shift['shift_end']
    frames={}
    initial=None
    previous=-10**9
    for t,z,r,raw in c.execute('SELECT t,zone,radius,ids FROM feed WHERE shift_id=? ORDER BY t,rowid',(sid,)):
        frames[t]=(z,r,raw)
        if initial is None and t-previous>=15:
            previous=t
            if zones.get(z):
                initial=t
    assert initial is not None and start<=initial<=start+300
    bids=list(c.execute("""
        SELECT b.*,o.cancel_ts FROM bid_features b JOIN orders o USING(order_id)
        WHERE b.shift_id=? AND b.bid_ts BETWEEN ? AND ? ORDER BY b.bid_ts,b.bid_id
    """,(sid,start,end)))
    tried={}
    blocked=[]
    for b in bids:
        tried.setdefault(b['order_id'],b['bid_ts'])
        if not b['win']:
            continue
        finish=b['done_ts'] if b['done_ts'] is not None else b['cancel_ts']
        if finish is None or finish<b['accept_ts']:
            finish=end
        # Accept/finish bound the service interval. Known pending begins at
        # the bid that creates it, which is still admissible at that instant.
        blocked.append((b['bid_ts'],finish))
    cuts={initial,end}
    cuts.update(t for a,b in blocked for t in (a,b) if initial<t<end)
    stamps=sorted(t for t in frames if t<end)
    last=None
    for t in stamps:
        ctx=frames[t][:2]
        if ctx!=last and initial<t<end:
            cuts.add(t)
        last=ctx
    cuts=sorted(cuts)
    windows=[]
    for a,b in zip(cuts,cuts[1:]):
        if any(x<=a<y for x,y in blocked):
            continue
        z,r=frames[stamps[bisect_right(stamps,a)-1]][:2]
        if zones.get(z) and r>0:
            windows.append((a,b,z,r))
    observed=0
    for b in bids:
        t=b['bid_ts']
        if b['source']!='feed' or not initial<=t<end:
            continue
        if any(a<t<y for a,y in blocked):
            continue
        z,r=frames[stamps[bisect_right(stamps,t)-1]][:2]
        observed+=bool(zones.get(z) and r>0)
    return windows,stamps,frames,tried,observed


def integrate(fit,index,z,t,stop,expires,totals=None,wake=None):
    """Accumulate rate over a piecewise-constant book. Return an earlier arrival if empty."""
    exits=sorted(x for x in expires if x>t)
    i=0
    while t<stop:
        while i<len(exits) and exits[i]<=t:
            i+=1
        size=len(exits)-i
        if size==0 and wake is not None:
            earlier=wake(t,stop)
            if earlier<stop:
                stop=earlier
        cut=min(stop,(t//900+1)*900,exits[i] if size else math.inf)
        length=cut-t
        if totals is not None:
            totals['seconds']+=length
            totals['offer_seconds']+=length*size
            totals['empty_seconds']+=length*(size==0)
            if size:
                totals['expected_bids']+=length*fit.prob('action',action_keys(z,t,demand(index.market,z,t),size))
        t=cut
    return stop


def changes(stamps,a,b):
    return [a,*stamps[bisect_right(stamps,a):bisect_left(stamps,b)],b]


def historical_book(fit,index,windows,stamps,frames,tried):
    exact,known=Counter(),Counter()
    for a,b,z,r in windows:
        events=changes(stamps,a,b)
        for t,stop in zip(events,events[1:]):
            raw=frames[stamps[bisect_right(stamps,t)-1]][2]
            ids={int(x) for x in raw.split(';')} if raw else set()
            observed=[tried.get(oid,math.inf) for oid in ids]
            adjusted=[]
            for oid in ids:
                order=index.ids.get(oid)
                close=min((x for x in order[8:] if x is not None and x>=order[1]),default=math.inf) if order else math.inf
                adjusted.append(min(tried.get(oid,math.inf),close))
            integrate(fit,index,z,t,stop,observed,exact)
            integrate(fit,index,z,t,stop,adjusted,known)
    return exact,known


def generated_books(fit,index,windows,stamps,tried,seed):
    fixed,own=Counter(),Counter()
    market=MarketEngine(index,fit,seed)
    on_records=ExposureEngine(index,fit,market,seed)
    on_clock=ExposureEngine(index,fit,market,seed)

    def book(exposure,z,r,t):
        shown=exposure.show(z,r,t)
        return [min(market.closure(o)[0],tried.get(oid,math.inf)) for oid,(o,d) in shown.items()]

    for a,b,z,r in windows:
        on_records.before={}
        on_clock.before={}
        events=changes(stamps,a,b)
        for t,stop in zip(events,events[1:]):
            integrate(fit,index,z,t,stop,book(on_records,z,r,t),fixed)
        def wake(t,stop):
            return fit.feed_reach.next_arrival(index,z,r,t,stop)
        t=a
        while t<b:
            expires=book(on_clock,z,r,t)
            delay=fit.refresh_delay('search',t,unit(seed,t,5))
            stop=min(b,t+max(1,delay))
            t=integrate(fit,index,z,t,stop,expires,own,wake)
    return fixed,own


def day_replay(task):
    day,cohort,seeds=task
    c=db()
    fit=Fitted(json.loads((WORK/'calibrated.json').read_text()))
    shifts=[c.execute('SELECT * FROM shifts WHERE shift_id=?',(int(row['shift']),)).fetchone() for row in cohort]
    index=MarketIndex(c,(day-1)*DAY,max(sh['shift_end'] for sh in shifts),fit.data['lookback'])
    output=[]
    for original,shift in zip(cohort,shifts):
        sid=shift['shift_id']
        windows,times,frames,tried,observed=observed_shift(c,shift,index.zones)
        a,check=historical_book(fit,index,windows,times,frames,tried)
        for seed in seeds:
            b,d=generated_books(fit,index,windows,times,tried,int(unit(seed,sid)*2**50))
            for name,result in (('historical_feed',a),('historical_feed_recorded_closures',check),
                                ('generated_fixed_clock',b),('generated_own_clock',d)):
                assert result['seconds']==a['seconds']
                output.append(dict(shift=sid,driver=shift['driver_id'],day=day,split=original['split'],
                    seed=seed,variant=name,observed_bids=observed,all_feed_bids=int(original['feed_bids']),
                    seconds=result['seconds'],empty_seconds=result['empty_seconds'],
                    offer_seconds=result['offer_seconds'],expected_bids=result['expected_bids']))
    c.close()
    print('Controlled feed replay',day,len(shifts),flush=True)
    return output


if __name__=='__main__':
    groups=defaultdict(list)
    seeds=tuple(json.loads((OUT/'cohort_summary.json').read_text())['seeds'])
    for r in rows(OUT/'paired_replay.csv'):
        if r['side']=='historical' and int(r['seed'])==seeds[0]:
            groups[int(r['day'])].append(r)
    with ProcessPoolExecutor(max_workers=int(os.getenv('V2_WORKERS','4'))) as pool:
        output=[r for batch in pool.map(day_replay,((d,rs,seeds) for d,rs in sorted(groups.items()))) for r in batch]
    write(OUT/'feed_ablation.csv',output)
