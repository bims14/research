"""Estimate notification sends and reaction-to-bid transitions by driver state."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import json
import random

from common import END, OUT, TRAIN, VALID, WORK, db, dump, write
from model import Samples, Totals, band, demand, key, notice_context, notice_state_keys

c = db()
market = {(z,t): orders/(1+drivers) for z,t,orders,drivers in c.execute(
    'SELECT zone,slot_start,orders,drivers_in_feed FROM zone_demand'
)}
estimates = {k: Totals() for k in ('notice_state_rate','notice_state_reaction','notice_state_bid')}
samples = {k: Samples(random.Random(i)) for i,k in enumerate(
    ('notice_state_wave','notice_state_reaction_delay','notice_state_bid_delay'), 8341)}
audit = defaultdict(Counter)

def driver_phases(bids,start,end):
    spans = []
    for b in bids:
        if not b['win'] or b['accept_ts'] is None:
            continue
        a = b['accept_ts']
        stop = b['done_ts'] if b['done_ts'] is not None else b['cancel_ts']
        stop = end if stop is None else min(end,stop)
        pickup_end = min(stop,a+max(0,b['pickup_s'] or 0)) if b['done_ts'] is not None else stop
        spans.extend(((b['bid_ts'],a,'pending'),(a,pickup_end,'pickup'),(pickup_end,stop,'trip')))
    cuts = sorted({start,end,*(t for a,b,_ in spans for t in (a,b) if start<t<end)})
    ranks = {'idle':0,'pending':1,'pickup':2,'trip':3}
    labels = []
    for t in cuts:
        labels.append(max((label for a,b,label in spans if a<=t<b), key=ranks.get, default='idle'))
    return cuts, labels

def scan_shift(sh,split):
    sid,start,end = sh['shift_id'],sh['shift_start'],sh['shift_end']
    bids = list(c.execute('''SELECT b.*,o.cancel_ts FROM bid_features b LEFT JOIN orders o USING(order_id)
                             WHERE b.shift_id=? AND b.in_shift=1 ORDER BY b.bid_ts,b.bid_id''',(sid,)))
    notices = list(c.execute('''SELECT * FROM smart_notifications WHERE shift_id=? AND sent_ts>=? AND sent_ts<?
                                ORDER BY sent_ts,rowid''',(sid,start,end)))
    cuts,labels = driver_phases(bids,start,end)
    def phase(t,before=False):
        lookup = bisect_left if before else bisect_right
        return labels[max(0,lookup(cuts,t)-1)]

    reactions = defaultdict(list)
    for i,n in enumerate(notices):
        t = n['reaction_ts']
        if t is not None and n['sent_ts']<=t<end:
            reactions[n['order_id']].append((t,i))
    for rs in reactions.values():
        rs.sort()
    matched = {}
    for b in bids:
        if b['source']!='smartnotif':
            continue
        rs = reactions[b['order_id']]
        # Same shift and order, most recent reaction at or before the bid.
        j = bisect_right(rs,(b['bid_ts'],len(notices)))-1
        if j>=0:
            matched.setdefault(rs[j][1],b['bid_ts'])
        else:
            audit[split,'all']['unlinked_notice_bids']+=1

    frames = [(t,z) for t,z in c.execute(
        'SELECT t,zone FROM feed WHERE shift_id=? AND t>=? AND t<? ORDER BY t,rowid',(sid,start,end))]
    if frames:
        first = frames[0][0]
        edges = sorted({*cuts, *(t for t,_ in frames), *range((start//900+1)*900,end,900)})
        frame_times = [t for t,_ in frames]
        send_times = [n['sent_ts'] for n in notices]
        for a,b in zip(edges,edges[1:]):
            if a<first:
                continue
            z = frames[bisect_right(frame_times,a)-1][1]
            st = phase(a)
            audit[split,st]['seconds']+=b-a
            if split=='train':
                estimates['notice_state_rate'].add(notice_state_keys(st,z,a,demand(market,z,a)),0,b-a)
        # Attribute events to the same zone and state used for person-time.
        for t in send_times:
            j = bisect_right(frame_times,t)-1
            if j>=0 and split=='train':
                z = frames[j][1]
                for k in ('*',*notice_state_keys(phase(t),z,t,demand(market,z,t))):
                    estimates['notice_state_rate'][k][1]+=1

    for i,n in enumerate(notices):
        sent,reacted = n['sent_ts'],n['reaction_ts']
        wave,pickup = n['wave'],n['pickup_m']
        state = phase(sent)
        audit[split,state]['sent']+=1
        has_reaction = reacted is not None and sent<=reacted<end
        if split=='train':
            estimates['notice_state_reaction'].add(notice_context(state,wave,pickup,sent),has_reaction)
            for k in ('*',state,key(state,band(sent))):
                samples['notice_state_wave'].add(k,wave)
        if not has_reaction:
            continue
        reaction_state = phase(reacted,before=True)
        audit[split,reaction_state]['reactions']+=1
        bid_at = matched.get(i)
        if bid_at is not None:
            audit[split,reaction_state]['matched_bids']+=1
            audit[split,reaction_state]['matched_bids_after_idle']+=phase(bid_at,before=True)=='idle'
            audit[split,reaction_state]['matched_bids_same_second']+=reacted==bid_at
        if split=='train':
            samples['notice_state_reaction_delay'].add(key(state,wave),reacted-sent)
            samples['notice_state_reaction_delay'].add('*',reacted-sent)
            estimates['notice_state_bid'].add(notice_context(reaction_state,wave,pickup,reacted),bid_at is not None)
            if bid_at is not None:
                samples['notice_state_bid_delay'].add(reaction_state,bid_at-reacted)
                samples['notice_state_bid_delay'].add('*',bid_at-reacted)

for split,start,end in (('train',0,TRAIN),('validation',TRAIN,VALID),('test',VALID,END)):
    for sh in c.execute('''SELECT s.* FROM shifts s JOIN cohort USING(shift_id)
                           WHERE shift_start>=? AND shift_end<=? ORDER BY shift_start''',(start,end)):
        scan_shift(sh,split)
    print('Notification state audit',split,{ph:dict(v) for (part,ph),v in audit.items() if part==split},flush=True)

path=WORK/'fitted.json'
model=json.loads(path.read_text())
model['stats'].update({k:dict(v) for k,v in estimates.items()})
model['samples'].update({k:dict(v) for k,v in samples.items()})
model['n_samples'].update({k:dict(v.n) for k,v in samples.items()})
dump(path,model)
write(OUT/'notification_state_history.csv',
      (dict(split=split,state=phase,metric=k,value=value)
       for (split,phase),counts in sorted(audit.items()) for k,value in sorted(counts.items())))
