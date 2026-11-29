"""Out-of-time ranks of the logged bid among feasible observed alternatives."""
from collections import defaultdict, Counter
import csv
import itertools
import json
import math
from common import WORK, db, write_csv, write_json
from models import predict
from stats import paired, quant

DAY=86400
c=db()
fitted=json.loads((WORK/'models.json').read_text())
orders={r[0]:tuple(r)[1:] for r in c.execute("""SELECT order_id,created_ts,passenger_price,trip_duration_s,
 trip_distance_m,from_zone,to_zone FROM orders WHERE created_ts>=16*86400""")}
demand={(z,t):v for z,t,v in c.execute('SELECT zone,slot_start,1.0*orders/(1+drivers_in_feed) FROM zone_demand WHERE slot_start>=16*86400')}
observed={r[0]:(r[1],r[2],r[3]) for r in c.execute('SELECT bid_id,win,completed,source FROM bid_features WHERE day>=17 AND in_shift=1')}
windows=defaultdict(Counter)
eval_by=defaultdict(list)
effects=[]
rank_bins=defaultdict(Counter)
choice_context=Counter()
holds=[]
def metrics(ranks):
    n=len(ranks)
    return dict(n=n,median_rank=quant(ranks)['p50'],recall_1=sum(x<=1 for x in ranks)/n,
        recall_3=sum(x<=3 for x in ranks)/n,recall_5=sum(x<=5 for x in ranks)/n,
        recall_10=sum(x<=10 for x in ranks)/n,ndcg_5=sum(1/math.log2(x+1) for x in ranks if x<=5)/n)
with (WORK/'choice_sets.csv').open(newline='') as file:
    reader=csv.reader(file)
    next(reader)
    for _,group in itertools.groupby(reader, key=lambda r:r[0]):
        first=next(group)
        if int(first[3])<17*DAY: continue
        bid,shift,driver,t=map(int,first[:4])
        source=first[4]
        at=int(first[5]); lag=t-at
        label=observed.get(bid)
        rows=[first,*group]
        selected=next((r for r in rows if r[9]=='1'),None)
        picked=selected is not None and int(selected[8])>=0
        for limit in (10,15,30,60,120):
            if lag<=limit:
                g=windows[(source,limit)]
                g['anchors']+=1;g['chosen_present']+=picked
        if source!='feed' or not picked or lag>30: continue
        candidate=[]
        for r in rows:
            oid,km,positive=map(int,r[7:10])
            if km<0 or oid not in orders: continue
            created,price,duration,distance,from_z,to_z=orders[oid]
            if price is None or price<=0 or duration is None or duration<=0 or created>at: continue
            hour=t//3600%24
            pressure=demand.get((from_z,t//900*900-900))
            args=dict(price=price,pickup=km,duration=duration,age=t-created,pressure=pressure,premium=0,
                      hour=hour,source='feed',zone=from_z,driver=driver)
            p=predict(fitted['win_market'],args)
            completion=predict(fitted['completion_market'],args)
            pp=predict(fitted['win_personal'],args)*completion
            time=5+duration+km*.144
            gain=price-10*(km+distance)/1000
            pnet=p*completion*gain
            v=fitted['zone_value']['zone_hour']['30']
            baseline=fitted['zone_value']['global']['30']
            vdelta=v.get(f'{to_z}|{hour//4}',baseline)-v.get(f'{from_z}|{hour//4}',baseline)
            scores=dict(M1=price,M2=-km,M3=price/time,M4=pnet/(p*time+(1-p)*15+5),
                M5=p*completion*(gain+vdelta)/(p*time+(1-p)*15+5),M6=pp*(gain+vdelta)/(pp*time+(1-pp)*15+5),
                gross_km=price/max(300,km+distance),
                win=p,destination=v.get(f'{to_z}|{hour//4}',baseline))
            candidate.append((oid,positive,km,price,scores))
        chosen=next((r for r in candidate if r[1]),None)
        if chosen is None: continue
        choice_context['all_contexts']+=1
        if len(candidate)<2: continue
        choice_context['multichoice_contexts']+=1
        size=len(candidate)
        choice_context['alternative_count']+=size-1
        choice_context['exists_closer']+=any(r[2]<chosen[2] for r in candidate)
        choice_context['exists_better_M3']+=any(r[4]['M3']>chosen[4]['M3'] for r in candidate)
        choice_context['exists_better_M5']+=any(r[4]['M5']>chosen[4]['M5'] for r in candidate)
        choice_context['exists_better_destination']+=any(r[4]['destination']>chosen[4]['destination'] for r in candidate)
        # Deterministic tie-break prevents all equal scores being counted as top one.
        ranks={}
        for k,val in chosen[4].items():
            rank=1+sum((r[4][k],-r[0])>(val,-chosen[0]) for r in candidate)
            ranks[k]=rank
            eval_by[k].append(rank)
            rank_bins[k][min(rank,16)]+=1
            if label and label[1]:
                eval_by[k+'/done'].append(rank)
        effects.append((driver,float(ranks['M6']<=3)-float(ranks['M5']<=3)))
        if chosen[3]>=500:
            choice_context['price_500_plus']+=1
            choice_context['price_500_plus_not_top5_M3']+=ranks['M3']>5

totals=Counter(r[2] for r in observed.values())
out=[dict(policy=k,**metrics(v)) for k,v in eval_by.items()]
write_csv('choice_ranking_metrics.csv',out)
write_csv('choice_link_coverage.csv',[dict(source=s,max_lag_sec=l,anchors=g['anchors'],chosen_present=g['chosen_present'],observed_bids=totals[s]) for (s,l),g in sorted(windows.items())],WORK)
write_csv('choice_rank_hist.csv',[dict(policy=p,rank=b,n=n) for p,h in rank_bins.items() for b,n in sorted(h.items())],WORK)
write_json('choice_context.json',dict(context=choice_context,H9_recall=paired(effects),
                  n_bid_rows=len(observed),bid_source_totals=totals,lags=[dict(source=s,lag=l,**v) for (s,l),v in sorted(windows.items())]),WORK)
print('choices',choice_context, 'M5/M6 recall',next((r for r in out if r['policy']=='M5'),None),next((r for r in out if r['policy']=='M6'),None),flush=True)
