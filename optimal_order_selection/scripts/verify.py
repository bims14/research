"""Check experiment alignment, test separation and report artifacts."""
from collections import Counter,defaultdict
from pathlib import Path
from xml.etree import ElementTree
import ast
import hashlib
import gzip
import json
import math
import os
import re
from common import OUT,ROOT,DATA,csvrows,dump

jsondoc=lambda n:json.loads((OUT/(n+'.json')).read_text())
sample=jsondoc('scenario_sample')['shifts']
sizes=Counter(x['split'] for x in sample)
assert sizes=={'validation':36,'test':120}
for fold in sizes:
    s=[x for x in sample if x['split']==fold]
    assert len({x['driver_id'] for x in s})==len(s)==len({x['shift_id'] for x in s})
    assert all((14<=x['day']<17) if fold=='validation' else (17<=x['day']<21) for x in s)
assert {s['shift_id'] for s in sample if s['split']=='test'}.isdisjoint(
    {s['shift_id'] for s in sample if s['split']=='validation'})
allcsv={}
for file in sorted(OUT.glob('*.csv')):
    rs=list(csvrows(file.name,OUT))
    assert rs and all(None not in x and all(v is not None for v in x.values()) for x in rs),file
    allcsv[file.stem]=len(rs)
for r in csvrows('bid_probability_metrics.csv',OUT):
    assert all(0<=float(r[key])<=1 for key in ('brier','ece','pr_auc','positive'))
for r in csvrows('waiting_validation.csv',OUT):
    assert 0<=float(r['brier'])<=1
a=defaultdict(set)
for r in csvrows('paired_test_runs.csv',OUT):
    k=r['regime'],r['policy']
    key=r['shift'],r['driver'],r['seed']
    assert key not in a[k]
    assert all(math.isfinite(float(r[x])) and float(r[x])>=0 for x in ('gross','rides','pickup','drive','line','bids'))
    a[k].add(key)
for (reg,policy),value in a.items():
    assert value==a[reg,'nearest']
    assert len(value)==(720 if reg=='normal' else 360)
for r in csvrows('noninferiority.csv',OUT):
    assert float(r['holm_one_sided_p'])>=float(r['one_sided_p'])-1e-12
    assert (r['noninferior_familywise']=='True')==(float(r['holm_one_sided_p'])<.05)
model=jsondoc('environment_calibration')
assert model['verified_stock_shift']
assert model['numerical_checks']=={'one_mark_expected':50,'semi_markov_q':70}
environment={(x['mask'],x['metric']):x for x in jsondoc('experiment_results')['environment']}
for k in ('gross','rides','drive','bids'):
    actual=environment[(31,k)]['replay']-environment[(0,k)]['replay']
    cumulative=sum(x['effect'] for x in jsondoc('experiment_results')['shapley'] if x['outcome']==k)
    assert math.isclose(actual,cumulative,abs_tol=1e-8)
for p in (OUT/'scripts').glob('*.py'):ast.parse(p.read_text())
for p in sorted((OUT/'figures').glob('*.svg')):ElementTree.parse(p)
for file in OUT.glob('*.md'):
    for path in re.findall(r'\]\(([^)\s#]+)(?:#[^)]*)?\)',file.read_text()):
        if not path.startswith(('https:','http:','#','mailto:')):assert (file.parent/path).exists(),(str(file),path)
for doc in ('README.md','report.md','literature.md','mathematics.md'):
    assert (OUT/doc).stat().st_size>1000
fitted=json.loads(gzip.decompress((OUT/'fitted_models.json.gz').read_bytes()))
assert set(fitted)=={'arrival','bid','service','replay'}
assert len(fitted['arrival'])==57*6*4
path=Path(os.environ.get('DRIVEE_ENGINE',ROOT/'boilerplate-fullstack/frontend/src/experiment/engine.ts'))
dump('verification.json',dict(separate_time_cohorts=sizes,paired_cohorts=len(a),paired_outcomes=allcsv['paired_test_runs'],
    factorial_runs=120*2*32,independent_driver_clusters_main=120,
    engine_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    source_bytes={v.name:v.stat().st_size for v in sorted(DATA.glob('*.csv'))},
    computed_csv_sizes=allcsv,figures=len(list((OUT/'figures').glob('*.svg'))),
    checks=['finite payoffs','Poisson mark maximum and Bellman fixture','identical stock baseline on one scene',
            'matched shift and seed keys','temporal cohorts','Shapley sums to total','Brier bounds','figure and document links']))
print('Verified paired samples, split, numeric checks, Shapley, metrics and figures.')
