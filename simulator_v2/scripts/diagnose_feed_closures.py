"""Compare risk sets and expiry on identical historical frames."""
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import json
import os

from common import DAY, OUT, TRAIN, WORK, db, rows, write
from engine import ExposureEngine, Fitted, MarketEngine, MarketIndex, unit

SEEDS = (109, 577, 1091)


def recorded_close(order):
    # Unobserved competitors make this an optimistic benchmark.
    return min((t for t in order[8:10] if t is not None and t >= order[1]), default=float('inf'))


def day_audit(task):
    day, shift_ids = task
    c = db()
    fit = Fitted(json.loads((WORK/'calibrated.json').read_text()))
    shifts = [c.execute('SELECT * FROM shifts WHERE shift_id=?',(sid,)).fetchone() for sid in shift_ids]
    end = max(s['shift_end'] for s in shifts)
    index = MarketIndex(c,(day-1)*DAY,end,fit.data['lookback'])
    counts=Counter()
    for shift in shifts:
        sid=shift['shift_id']
        start,end=shift['shift_start'],shift['shift_end']
        busy=[]
        for a,done,cancel in c.execute('''
            SELECT b.accept_ts,b.done_ts,o.cancel_ts FROM bid_features b JOIN orders o USING(order_id)
            WHERE b.shift_id=? AND b.in_shift=1 AND b.win=1
        ''',(sid,)):
            t=done if done is not None else cancel
            busy.append((a,t if t is not None and t>=a else end))
        frames=[]
        sampled_at=-10**9
        for t,z,r,ids in c.execute(
            'SELECT t,zone,radius,ids FROM feed WHERE shift_id=? AND t>=? AND t<? ORDER BY t,rowid',(sid,start,end)
        ):
            if t-sampled_at<15:continue
            sampled_at=t
            frames.append((t,z,r,ids))
        markets=[MarketEngine(index,fit,int(unit(seed,sid)*2**50)) for seed in SEEDS]
        exposures=[ExposureEngine(index,fit,market,market.seed) for market in markets]
        previous=set()
        for j,(t,z,r,ids) in enumerate(frames):
            shown=set(map(int,ids.split(';'))) if ids else set()
            if j%7 or not index.zones.get(z) or r<=0 or any(a<=t<b for a,b in busy):
                previous=shown
                continue
            next_frame=frames[j+1][0] if j+1<len(frames) else end
            mid=t+(next_frame-t)//2
            pool={o[0]:o for o,_,_ in fit.feed_reach.candidates(index,z,t,r,fit.data['lookback'],lambda o,t:True)}
            known={oid for oid,o in pool.items() if recorded_close(o)>=t}
            counts.update(frames=1,shown=len(shown),potential=len(pool),recorded_open=len(known),
                          historical_shown_geo=len(shown&pool.keys()),historical_shown_recorded_open=len(shown&known))
            for market,exposure in zip(markets,exposures):
                modeled={oid for oid,o in pool.items() if market.alive(o,t)}
                exposure.before=previous
                selected=exposure.show(z,r,t)
                counts.update(scenarios=1,simulated_open=len(modeled),records_and_simulated_open=len(known&modeled),
                    baseline_shown_recorded_open=len(shown&known),historical_shown_simulated_open=len(shown&modeled),
                    historical_shown_removed_by_simulation=len((shown&known)-modeled),selected=len(selected),
                    simulated_pool_shortfall_for_historical_size=max(0,len(shown)-len(modeled)),
                    selected_at_midpoint=sum(market.alive(o,mid) for o,d in selected.values()),
                    historical_shown_alive_at_midpoint=sum(recorded_close(pool[oid])>=mid for oid in shown&known),
                    empty_market=int(not modeled),market_smaller_than_observed=int(len(modeled)<len(shown)))
            previous=shown
    print('market funnel',day,dict(counts),flush=True)
    return day,counts


def cadence_training():
    c=db()
    totals=defaultdict(Counter)
    for shift in c.execute('SELECT s.* FROM shifts s JOIN cohort USING(shift_id) WHERE shift_end<=?',(TRAIN,)):
        sid,start,end=shift['shift_id'],shift['shift_start'],shift['shift_end']
        trips=[]
        for accept,done,cancel in c.execute("""
            SELECT b.accept_ts,b.done_ts,o.cancel_ts FROM bid_features b JOIN orders o USING(order_id)
            WHERE b.shift_id=? AND b.in_shift=1 AND b.win=1
        """,(sid,)):
            finish=done if done is not None else cancel
            trips.append((accept,finish if finish is not None and finish>=accept else end))
        previous=None
        for (t,) in c.execute('SELECT t FROM feed WHERE shift_id=? AND t>=? AND t<=? ORDER BY t,rowid',(sid,start,end)):
            if previous is not None and t-previous<15:
                continue
            if previous is not None:
                duration=t-previous
                if any(a<=previous<b for a,b in trips):
                    group='busy_at_start'
                elif any(previous<a<t for a,b in trips):
                    group='started_trip_before_next_frame'
                else:
                    group='no_observed_trip_between_frames'
                for k in ('all',group):
                    totals[k].update(n=1,seconds=duration,over_60=duration>60,over_120=duration>120)
            previous=t
    c.close()
    write(OUT/'feed_refresh_training_audit.csv',(dict(group=k,**counts) for k,counts in totals.items()))
    return dict(totals)


if __name__=='__main__':
    cohorts=defaultdict(list)
    for r in rows(OUT/'paired_replay.csv'):
        if r['side']=='historical' and int(r['seed'])==SEEDS[0]:
            cohorts[int(r['day'])].append(int(r['shift']))
    with ProcessPoolExecutor(max_workers=int(os.getenv('V2_WORKERS','4'))) as pool:
        result=list(pool.map(day_audit,sorted(cohorts.items())))
    write(OUT/'feed_closure_audit.csv',
          (dict(day=day,split='validation' if day<18 else 'test',**counts) for day,counts in result))
    cadence_training()
