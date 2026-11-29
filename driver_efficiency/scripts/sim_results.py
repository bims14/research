"""Pair policy outcomes, compare replay to history and evaluate Pareto constraints."""
import csv
from collections import defaultdict
from statistics import mean, median
from common import WORK,write_csv,write_json
from stats import paired,quant

def number(s):
    return float(s) if s else None

rows=[]
for filename in ('simulation_runs.csv','simulation_extended.csv'):
    p=WORK/filename
    if not p.exists(): continue
    with p.open(newline='') as f:
        for z in csv.DictReader(f):
            keep={'split','policy','regime','shift','driver','day','hour'}
            r={k:v if k in keep else number(v) for k,v in z.items()}
            rows.append(r)
            alt=dict(r)
            alt['policy']+='_stop500'
            for k in ('gross','pickup','drive','offers','attempts','failed','line'):
                outkey=k+'_km' if k=='pickup' else k+'_s' if k in ('line','drive') else k
                alt[outkey]=r[k+'_if_stop500']
            alt['completed']=None
            rows.append(alt)
groups=defaultdict(list)
for x in rows:
    groups[(x['split'],x['regime'],x['policy'])].append(x)
keys=['gross','pickup_km','trip_km','drive_s','line_s','offers','attempts','failed','completed',
      'history_gross','history_rides','history_pickup','competitor_coverage']
table=[]
by_group={}
effects={}
for (split,regime,policy),rs in sorted(groups.items()):
    base={(r['shift'],r['seed']):r for r in groups[(split,regime,'M2')]}
    base_mean=mean(r['gross'] for r in base.values())
    summarize={k:mean(x[k] for x in rs if x[k] is not None) if any(x[k] is not None for x in rs) else None for k in keys}
    if policy.endswith('_stop500'):
        summarize['trip_km']=None # stop file records total driving seconds and empty km
    r=dict(split=split,regime=regime,policy=policy,shifts=len({x['shift'] for x in rs}),replications=len(rs),
          gross_ratio=summarize['gross']/base_mean,**summarize)
    pairs=[(x,base[(x['shift'],x['seed'])]) for x in rs]
    all_delta={k:paired((x['driver'],x[k]-b[k]) for x,b in pairs if x[k] is not None)
               for k in ('gross','pickup_km','drive_s','line_s','offers','attempts','failed')}
    gross=all_delta['gross']
    hit=[x['target_500_s'] for x in rs if x['target_500_s'] is not None]
    r.update(delta_gross=gross['effect'],gross_ci_low=gross['low'],gross_ci_high=gross['high'],
             zero_trip_share=sum(x['gross']==0 for x in rs)/len(rs),
             target_500_miss=1-len(hit)/len(rs),median_minutes_500=median(hit)/60 if hit else None,
             cheaper_pickup_pct_delta=(r['pickup_km']/mean(x['pickup_km'] for x in base.values())-1)*100,
             fewer_offers_pct_delta=(r['offers']/mean(x['offers'] for x in base.values())-1)*100,
             fewer_attempts_pct_delta=(r['attempts']/mean(x['attempts'] for x in base.values())-1)*100,
             hours=(r['line_s']/3600))
    r.update(history_gross_bias=None, history_gross_mae=None)
    if not policy.endswith('_stop500'):
        observed=[(x['driver'],x['gross']-x['history_gross']) for x in rs]
        r['history_gross_bias']=paired(observed)['effect']
        r['history_gross_mae']=mean(abs(x[1]) for x in observed)
    table.append(r)
    by_group[(split,regime,policy)]=r
    effects['/'.join((split,regime,policy))]=all_delta
fixed=defaultdict(list)
for r in table: fixed[(r['split'],r['regime'])].append(r)
objectives=['offers','pickup_km','line_s','drive_s','attempts','failed']
pareto=[]
best={}
for k,rs in fixed.items():
    split,regime=k
    for proxy in objectives:
        for x in rs:
            dominated=any((y['gross']>=x['gross'] and y[proxy]<=x[proxy]) and
                          (y['gross']>x['gross'] or y[proxy]<x[proxy]) for y in rs)
            if not dominated:
                pareto.append(dict(split=split,regime=regime,proxy=proxy,policy=x['policy'],
                                   workload=x[proxy],gross=x['gross'],gross_ratio=x['gross_ratio']))
        for threshold in (1.,.99,.98,.95):
            eligible=[x for x in rs if x['gross_ratio']>=threshold]
            if eligible:
                best[(split,regime,proxy,threshold)]=min(eligible,key=lambda x:(x[proxy],-x['gross'],x['policy']))
constraint_rows=[]
for (split,regime,proxy,threshold),x in best.items():
    base=by_group[(split,regime,'M2')]
    b={(r['shift'],r['seed']):r for r in groups[(split,regime,'M2')]}
    bound=paired((r['driver'],r['gross']-threshold*b[(r['shift'],r['seed'])]['gross']) for r in groups[(split,regime,x['policy'])])
    selected=best[('validation',regime,proxy,threshold)]['policy']
    tested=by_group[(split,regime,selected)]
    selected_bound=paired((r['driver'],r['gross']-threshold*b[(r['shift'],r['seed'])]['gross'])
                          for r in groups[(split,regime,selected)])
    constraint_rows.append(dict(split=split,regime=regime,proxy=proxy,revenue_constraint=threshold,
           point_frontier_policy=x['policy'],point_frontier_workload=x[proxy],baseline_workload=base[proxy],
           point_frontier_gross_ratio=x['gross_ratio'],point_frontier_ci_low=bound['low'],
           point_frontier_ci_high=bound['high'],point_frontier_ci_meets=bound['low']>=0,
           validation_selected=selected,validation_selected_workload=tested[proxy],
           validation_selected_gross_ratio=tested['gross_ratio'],
           validation_selected_ci_low=selected_bound['low'],validation_selected_ci_high=selected_bound['high'],
           validation_selected_point_meets=tested['gross_ratio']>=threshold,
           validation_selected_ci_meets=selected_bound['low']>=0))
historical=[]
for split,regime in fixed:
    subset=groups[(split,regime,'M2')]
    unique={r['shift']:r for r in subset}
    reference=by_group[(split,regime,'M2')]
    hist_row=dict.fromkeys(table[0])
    hist_row.update(split=split,regime=regime,policy='M0',shifts=len(unique),replications=len(unique),
        gross=mean(x['history_gross'] for x in unique.values()),pickup_km=mean(x['history_pickup'] for x in unique.values()),
        completed=mean(x['history_rides'] for x in unique.values()),
        line_s=reference['line_s'],hours=reference['hours'])
    hist_row.update(gross_ratio=hist_row['gross']/reference['gross'],history_gross=hist_row['gross'])
    historical.append(hist_row)
write_csv('model_comparison.csv',table+historical)
write_csv('pareto_frontier.csv',pareto)
write_csv('revenue_constraints.csv',constraint_rows)
hist={}
for regime in sorted({r['regime'] for r in rows}):
    xs=groups[('test',regime,'M2')]
    hist[regime]=dict(n_shifts=len(set(r['shift'] for r in xs)),mean_gross=mean(x['gross'] for x in xs),history_gross=mean(x['history_gross'] for x in xs),
       mean_rides=mean(x['completed'] for x in xs),history_rides=mean(x['history_rides'] for x in xs),
       zero_sim_gross=mean(x['gross']==0 for x in xs),zero_hist_gross=mean(x['history_gross']==0 for x in xs),
       pickup_sim=mean(x['pickup_km'] for x in xs),pickup_history=mean(x['history_pickup'] for x in xs),
       coverage=mean(x['competitor_coverage'] for x in xs),
       mae=mean(abs(x['gross']-x['history_gross']) for x in xs),
       diff=paired((x['driver'],x['gross']-x['history_gross']) for x in xs),
       sim_quantiles=quant(mean(x['gross'] for x in xs if x['shift']==sid) for sid in sorted({r['shift'] for r in xs})),
       historical_quantiles=quant(next(x['history_gross'] for x in xs if x['shift']==sid) for sid in sorted({r['shift'] for r in xs})))
comparisons={}
for a,b in [('M4','M3'),('M5','M4'),('M6','M5'),('M7_60','M2'),('M7_60_stop500','M2'),('M7_180','M2'),('M7_240','M2'),('M7_300','M2'),('M7_short','M2'),('M7_short60','M2'),('Lab','M2')]:
    for regime in sorted({r['regime'] for r in rows}):
        lhs=groups[('test',regime,a)]; rhs={(x['shift'],x['seed']):x for x in groups[('test',regime,b)]}
        if not lhs or not rhs: continue
        comparisons[f'{regime}/{a}-{b}']={k:paired((x['driver'],x[k]-rhs[(x['shift'],x['seed'])][k]) for x in lhs)
              for k in ('gross','pickup_km','offers','drive_s','line_s')}
selected={}
for regime in sorted({r['regime'] for r in rows}):
    for proxy in objectives:
        for floor in (1.,.99,.98,.95):
            p=best[('validation',regime,proxy,floor)]['policy']
            x=by_group[('test',regime,p)]
            selected[f'{regime}/{proxy}/{floor}']=x
write_json('simulation_summary.json',dict(history=hist,effects=effects,paired=comparisons,validation_selected_test=selected),WORK)
print('simulation summary',hist,flush=True)
