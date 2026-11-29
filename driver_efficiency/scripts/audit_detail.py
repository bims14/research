"""Numerical source profiles and reproducible artifact provenance."""
import csv
import hashlib
import platform
from pathlib import Path
from common import DATA,OUT,ROOT,WORK,db,spec,SCHEMAS,write_json
from stats import quant

c=db(); out={}
for t in SCHEMAS:
    if t=='feed_snapshots': continue
    out[t]={}
    for col,kind in spec(t):
        if kind in ('i','f') and not col.endswith('_id'):
            out[t][col]=quant(x[0] for x in c.execute(f'SELECT {col} FROM {t} WHERE {col} IS NOT NULL'))
print('Numerical profiles calculated',flush=True)
with (WORK/'feed_histograms.csv').open(newline='') as f:
    hist={}
    for field,idx,n in list(csv.reader(f))[1:]:
        if field=='day': continue
        hist.setdefault(field,{})[int(idx)]=int(n)
    out['feed_snapshot_distribution']={k:{'n':sum(h.values()),'q':{} } for k,h in hist.items()}
    for k,h in hist.items():
        for p in (.1,.25,.5,.75,.9,.95,.99):
            cumulative=0
            rank=(sum(h.values())-1)*p
            for idx,n in sorted(h.items()):
                cumulative+=n
                if cumulative>rank:
                    out['feed_snapshot_distribution'][k]['q'][str(p)]=idx if k=='radius_m' else [idx*500,idx*500+500]
                    break
order_repeat=list(c.execute("""WITH grp AS (SELECT order_id,count(*) AS n,count(DISTINCT driver_id) AS users,max(wave) AS last_wave
  FROM smart_notifications GROUP BY 1)
 SELECT count(*) AS orders,sum(n>=2) AS multiple_deliveries,sum(users>=2) multiple_drivers,
        avg(n) AS avg_deliveries,max(n) AS max_deliveries FROM grp"""))
out['notification_repetition_across_drivers']=[dict(x) for x in order_repeat]
engine=Path(__import__('os').environ.get('DRIVEE_ENGINE',ROOT/'boilerplate-fullstack/frontend/src/experiment/engine.ts'))
sim={}
for file in ('simulation_runs.csv','simulation_extended.csv'):
    p=WORK/file
    if p.exists():
        with p.open() as f: sim[file]=sum(1 for _ in f)-1
write_json('numeric_source_profiles.json',out)
write_json('provenance.json',dict(input_bytes={p.name:p.stat().st_size for p in sorted(DATA.glob('*.csv'))},
    engine_sha256=hashlib.sha256(engine.read_bytes()).hexdigest(),
    python=platform.python_version(),sqlite=__import__('sqlite3').sqlite_version,
    simulation_pair_records=sim,study_seed=247))
