"""Validation-locked selection, paired inference, Pareto and Shapley decomposition."""
from collections import defaultdict
from statistics import mean
from math import factorial
import json
import sys
from common import WORK,OUT,csvrows,dump,paired,table

axes=('drive','pickup','bids','line')
MAINTAIN=(1.,.99,.98,.95)
primary=('nearest','rate','static700','static1000','static1300','dynamic85','dynamic110','reservation','smdp','smdp_gross')
def read(name):
    for r in csvrows(name):
        yield dict(split=r['split'],regime=r['regime'],policy=r['policy'],shift=int(r['shift']),
            driver=int(r['driver']),mask=int(r['mask']),seed=int(r['seed']),
            **{k:float(r[k]) for k in ('gross','rides','pickup','tripKm','drive','offers','bids','loss','aborts','line',
                                      'history','history_rides','history_pickup','history_bids','history_drive')})
def groups(rows,*cols):
    out=defaultdict(list)
    for r in rows:out[tuple(r[k] for k in cols)].append(r)
    return out
def avg(rs,key):return mean(r[key] for r in rs)
def keyed(rs):return {(r['shift'],r['seed']):r for r in rs}

validation=list(read('policy_validation.csv'))
vg={x[0]:v for x,v in groups(validation,'policy').items()}
for rs in vg.values():assert len(rs)==len(vg['nearest'])
summary={p:{k:avg(v,k) for k in ('gross',*axes)} for p,v in vg.items()}
floor=summary['nearest']['gross']
picked={}
for axis in axes:
    for keep in MAINTAIN:
        candidates=[p for p in summary if p in primary or p.startswith('smdp_'+axis+'_')]
        good=[p for p in candidates if summary[p]['gross']>=keep*floor]
        p=min(good,key=lambda x:(summary[x][axis],-summary[x]['gross'],x))
        picked[(axis,keep)]=p
static=max((x for x in summary if x.startswith('static')),key=lambda x:summary[x]['gross'])
dynamic=max((x for x in summary if x.startswith('dynamic')),key=lambda x:summary[x]['gross'])
chosen=set(picked.values())|{'nearest','rate','reservation','smdp','smdp_gross',static,dynamic}
stress={'nearest','rate','smdp',picked[('drive',1.)],picked[('bids',1.)],picked[('pickup',1.)]}
if sys.argv[1]=='select':
    dump('policy_selection.json',dict(method='validation point constraint, candidate family within each workload, deterministic tie break',
        validation_clusters=len({r['driver'] for r in vg['nearest']}),test_policies=sorted(chosen),
        sensitivity_policies=sorted(stress),chosen_static=static,chosen_dynamic=dynamic,
        rules=[dict(workload=ax,revenue_floor=h,policy=p,**summary[p]) for (ax,h),p in picked.items()],
        all_validation=summary))
    table('policy_validation_summary.csv',[dict(policy=p,**s) for p,s in sorted(summary.items())])
    print('Validation picks',picked,flush=True)
    raise SystemExit(0)

declared=json.loads((OUT/'policy_selection.json').read_text())
assert set(declared['test_policies'])==chosen
test=list(read('policy_test.csv'))
tgroup=groups(test,'regime','policy')
normal={p:r for (g,p),r in tgroup.items() if g=='normal'}
assert set(normal)==chosen
assert all(len(x)==720 and len({z['driver'] for z in x})==120 for x in normal.values())
bycomp={}
for (reg,pol),xs in sorted(tgroup.items()):
    base=keyed(tgroup[(reg,'nearest')])
    res={f:paired(((x['driver'],x[f]-base[x['shift'],x['seed']][f]) for x in xs)) for f in ('gross',*axes)}
    cost,commission=(18,.12) if reg=='costly' else (5,0.) if reg=='cheap' else (10,.05)
    margin=lambda z:z['gross']*(1-commission)-cost*(z['pickup']+z['tripKm'])
    res['estimated_net']=paired((x['driver'],margin(x)-margin(base[x['shift'],x['seed']])) for x in xs)
    bycomp[(reg,pol)]={**{f:avg(xs,f) for f in ('gross','rides',*axes,'loss','aborts','offers')},
        'zero_rate':mean(x['gross']==0 for x in xs),'n':len(xs),'estimated_net':mean(map(margin,xs)),
        'gross_ratio':avg(xs,'gross')/avg(tgroup[(reg,'nearest')],'gross'),
        'drivers':len({x['driver'] for x in xs}),'deltas':res}
def flat_result(x):
    return {k:v for k,v in x.items() if k!='deltas'}|{k+'_'+n:d[n] for k,d in x['deltas'].items() for n in ('effect','low95','high95')}
table('strategy_test.csv',[dict(regime=g,policy=p,**flat_result(x)) for (g,p),x in bycomp.items()])
for rows,filename in ((validation,'paired_validation_runs.csv'),(test,'paired_test_runs.csv')):
    # Keep paired outcomes small enough for research reuse; no individual feed inputs.
    table(filename,rows)

ni=[]
for h in MAINTAIN:
    for comparator in ('nearest','rate'):
        b=keyed(normal[comparator])
        tested=[]
        for p,rs in sorted(normal.items()):
            if p==comparator:continue
            x=paired((r['driver'],r['gross']-h*b[r['shift'],r['seed']]['gross']) for r in rs)
            tested.append(dict(comparator=comparator,policy=p,revenue_floor=h,baseline_gross=avg(normal[comparator],'gross'),
                               observed_ratio=avg(rs,'gross')/avg(normal[comparator],'gross'),**x))
        prev=0.
        for rank,row in enumerate(sorted(tested,key=lambda z:z['one_sided_p'])):
            prev=max(prev,min(1.,row['one_sided_p']*(len(tested)-rank)))
            row.update(holm_one_sided_p=prev,noninferior_raw=row['lower_one_sided95']>0,
                       noninferior_familywise=prev<.05)
        ni.extend(tested)
table('noninferiority.csv',ni)
selected_results=[]
primary_base=avg(normal['nearest'],'gross')
for (axis,h),p in picked.items():
    s=bycomp['normal',p];b=bycomp['normal','nearest']
    stat=next((x for x in ni if x['comparator']=='nearest' and x['policy']==p and x['revenue_floor']==h),None)
    ci=s['deltas'][axis]
    selected_results.append(dict(workload=axis,revenue_floor=h,validation_policy=p,
        test_gross=s['gross'],baseline_gross=b['gross'],test_gross_ratio=s['gross']/b['gross'],
        workload_baseline=b[axis],workload_policy=s[axis],workload_effect=ci['effect'],
        workload_low95=ci['low95'],workload_high95=ci['high95'],
        noninferior_familywise=stat['noninferior_familywise'] if stat else None,
        noninferiority_lower_rub=stat['lower_one_sided95'] if stat else None,
        identity=p=='nearest'))
table('revenue_constraints.csv',selected_results)
pareto=[]
for part,rs in (('validation',vg),('test',normal)):
    m={p:{key:avg(rs0,key) for key in ('gross',*axes)} for p,rs0 in rs.items()}
    for ax in axes:
        for p,x in sorted(m.items()):
            other=any(y['gross']>=x['gross'] and y[ax]<=x[ax] and (y['gross']>x['gross'] or y[ax]<x[ax]) for y in m.values())
            pareto.append(dict(split=part,workload=ax,policy=p,gross=x['gross'],amount=x[ax],pareto=not other))
table('pareto.csv',pareto)

ab=list(read('ablation.csv'))
abg=groups(ab,'mask')
assert len(abg)==32 and all(len(r)==240 for r in abg.values())
matrix=defaultdict(dict)
for r in ab:matrix[r['shift'],r['seed']][r['mask']]=r
decomp=[]
factors=('cadence','availability','win_completion','duration','reentry_wait')
for i,factor in enumerate(factors):
    weight={m:factorial(m.bit_count())*factorial(4-m.bit_count())/120 for m in range(32) if not (m&(1<<i))}
    for col in ('gross','rides','drive','bids'):
        data=[(v[0]['driver'],sum(w*(v[m|(1<<i)][col]-v[m][col]) for m,w in weight.items())) for v in matrix.values()]
        decomp.append(dict(factor=factor,outcome=col,**paired(data)))
table('shapley_decomposition.csv',decomp)
cal=[]
for m in (0,31):
    rs=abg[(m,)]
    for sim_key,hist_key in (('gross','history'),('rides','history_rides'),('drive','history_drive'),('bids','history_bids'),('pickup','history_pickup')):
        cal.append(dict(mask=m,metric=sim_key,replay=avg(rs,sim_key),observed=avg(rs,hist_key),
                        **paired((r['driver'],r[sim_key]-r[hist_key]) for r in rs)))
    cal.append(dict(mask=m,metric='zero',replay=mean(not r['gross'] for r in rs),observed=mean(not r['history'] for r in rs),
                    **paired((r['driver'],int(not r['gross'])-int(not r['history'])) for r in rs)))
table('environment_holdout.csv',cal)
sample=json.loads((OUT/'scenario_sample.json').read_text())
date_by={x['shift_id']:x['day']+1 for x in sample['shifts'] if x['split']=='test'}
days=[]
b=keyed(normal['nearest'])
for name,rs in sorted(normal.items()):
    for day in sorted(set(date_by.values())):
        a=[r for r in rs if date_by[r['shift']]==day]
        excluded=[r for r in rs if date_by[r['shift']]!=day]
        e=paired((r['driver'],r['gross']-b[r['shift'],r['seed']]['gross']) for r in excluded)
        days.append(dict(policy=name,december_day=day,observed_drivers=len(set(r['driver'] for r in a)),
            day_delta=mean(r['gross']-b[r['shift'],r['seed']]['gross'] for r in a),
            leave_one_day_out_delta=e['effect'],leave_one_day_out_lower=e['lower_one_sided95']))
table('leave_one_day_out.csv',days)
items={x['factor']:x['effect'] for x in decomp if x['outcome']=='gross'}
assert abs(sum(items.values())-(avg(abg[31,],'gross')-avg(abg[0,],'gross')))<1e-8
dump('experiment_results.json',dict(test={f'{g}/{p}':x for (g,p),x in bycomp.items()},environment=cal,
    shapley=decomp,selected_constraints=selected_results,noninferiority=ni))
print('Test strategies', sorted(normal),'Shapley gross:',items,flush=True)
