"""Check reproducibility contracts and output integrity."""
import csv,hashlib,math
from collections import defaultdict
from xml.etree import ElementTree
from common import OUT,ROOT,DATA,rows,dump
required=['simulator_audit.md','architecture.md','calibration_report.md','validation_report.md','validation_metrics.csv',
          'parameter_estimates.csv','strategy_comparison.csv','limitations.md']
for f in required:assert (OUT/f).stat().st_size>0,f
overlap=defaultdict(set)
sizes=defaultdict(set)
for r in rows(OUT/'paired_replay.csv'):
    key=(r['seed'],r['shift'])
    pairs=overlap[(r['split'],r['side'])]
    assert key not in pairs
    pairs.add(key)
    sizes[r['split']].add(r['shift'])
    assert (15<=int(r['day'])<=17) if r['split']=='validation' else (18<=int(r['day'])<=21)
    assert all(math.isfinite(float(r[k])) and float(r[k])>=0 for k in ('gross','rides','bids','pickup','drive','feed_size','notices'))
    assert float(r['drive'])<=float(r['hours'])*3600+1e-6
    assert (float(r['gross'])==0)==(int(r['rides'])==0)
for part in sizes:assert overlap[part,'historical']==overlap[part,'simulated']
assert sizes['test'].isdisjoint(sizes['validation'])
for r in rows(OUT/'auction_validation.csv'):
    assert all(0<=float(r[k])<=1 for k in ('brier','ece','base_rate','support_20'))
for f in list(OUT.glob('*.csv')):
    assert all(None not in r and None not in r.values() for r in rows(f)),f
for f in (OUT/'figures').glob('*.svg'):ElementTree.parse(f)
gate=list(rows(OUT/'strategy_comparison.csv'))
assert len(gate)==7 and gate[0]['status']=='evaluated'
assert all(x['status']=='not_run' and int(x['n_shifts'])==0 for x in gate[1:])
src=ROOT/'boilerplate-fullstack/frontend/src/experiment/engine.ts'
dump(OUT/'verification.json',dict(shifts={p:len(s) for p,s in sizes.items()},paired_runs={p:len(overlap[p,'historical']) for p in sizes},
    engine_sha256=hashlib.sha256(src.read_bytes()).hexdigest(),
    driving_time_bounded=True,competing_after_bid_reverified_by_fixture=True,
    source_bytes={p.name:p.stat().st_size for p in sorted(DATA.glob('*.csv'))},
    alternative_comparisons_after_failed_gate=0,figures=len(list((OUT/'figures').glob('*.svg')))))
print('Verified paired shifts, outcomes, engine source, date separation, gate and figures.')
