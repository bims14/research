"""Fit a refresh clock that censors intervals at changes of driver state."""
from bisect import bisect_right
from collections import Counter, defaultdict
import json

from common import TRAIN, WORK, db, dump
from model import band, key


def estimate(observations):
    at_risk=sum(observations.values())
    survival=1.0
    values=[]
    for t in sorted({time for time,event in observations}):
        events=observations[t,True]
        if events:
            survival*=1-events/at_risk
            values.append((t,1-survival))
        at_risk-=events+observations[t,False]
    return values


c=db()
samples=defaultdict(Counter)
for shift in c.execute('SELECT s.* FROM shifts s JOIN cohort USING(shift_id) WHERE shift_end<=?',(TRAIN,)):
    sid,start,end=shift['shift_id'],shift['shift_start'],shift['shift_end']
    markers=Counter()
    for accept,done,cancel in c.execute("""
        SELECT b.accept_ts,b.done_ts,o.cancel_ts FROM bid_features b JOIN orders o USING(order_id)
        WHERE b.shift_id=? AND b.in_shift=1 AND b.win=1
    """,(sid,)):
        stop=done if done is not None else cancel
        a,b=max(start,accept),min(end,stop if stop is not None and stop>=accept else end)
        if a<b:
            markers[a]+=1
            markers[b]-=1
    cuts=[start]
    busy=[False]
    current=0
    for t,delta in sorted(markers.items()):
        following=current+delta
        if bool(current)!=bool(following):
            if t==start:
                busy[0]=bool(following)
            elif t<end:
                cuts.append(t)
                busy.append(bool(following))
        current=following
    cuts.append(end)
    frames=[]
    for t, in c.execute('SELECT t FROM feed WHERE shift_id=? AND t>=? AND t<? ORDER BY t,rowid',(sid,start,end)):
        if not frames or t-frames[-1]>=15:
            frames.append(t)
    for t,nxt in zip(frames,frames[1:]+[end]):
        j=bisect_right(cuts,t)-1
        phase='busy' if busy[j] else 'search'
        first_cut=cuts[j+1]
        elapsed=min(nxt,first_cut)-t
        if elapsed<=0:
            continue
        event=nxt<first_cut
        for context in (phase,key(phase,band(t))):
            samples[context][elapsed,event]+=1

path=WORK/'fitted.json'
model=json.loads(path.read_text())
model['feed_refresh']={k:estimate(v) for k,v in samples.items()
                       if '|' not in k or sum(v.values())>=30}
model['feed_refresh_counts']={k:{'events':sum(v for (t,seen),v in hist.items() if seen),
                                 'censored':sum(v for (t,seen),v in hist.items() if not seen)}
                              for k,hist in samples.items()}
dump(path,model)
print('Feed refresh training',model['feed_refresh_counts']['search'],model['feed_refresh_counts']['busy'],flush=True)
