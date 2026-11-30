"""Replay the shipped Drivee Lab on exactly the shifts already replayed by v2."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from common import BASE, DAY, OUT, ROOT, WORK, db, dump, rows, write

LEGACY_COMMIT = 'b8490f0'
LEGACY_FILE = 'frontend/src/experiment/engine.ts'
HARNESS = Path(__file__).with_suffix('.mjs')


def node_executable():
    if os.getenv('NODE_BIN'):
        return os.environ['NODE_BIN']
    if shutil.which('node'):
        return shutil.which('node')
    candidates=sorted(Path.home().glob('.vscode-server/bin/*/node'))
    if candidates:
        return str(candidates[-1])
    raise FileNotFoundError('Set NODE_BIN to Node.js 24')


def prepare_day(reference, c, path):
    shift_rows = [c.execute('SELECT * FROM shifts WHERE shift_id=?',(int(r['shift']),)).fetchone() for r in reference]
    first=min(s['shift_start'] for s in shift_rows)
    last=max(s['shift_end'] for s in shift_rows)
    dist={f'{a}:{b}':d for a,b,d in c.execute('SELECT * FROM zone_distances')}
    zones=sorted({k.split(':')[0] for k in dist})
    orders=list(c.execute('SELECT * FROM orders WHERE created_ts BETWEEN ? AND ? ORDER BY created_ts,order_id',(first-1800,last)))
    times=[o['created_ts'] for o in orders]
    accepts=defaultdict(list)
    for o,d,t,b in c.execute('''
        SELECT order_id,driver_id,accept_ts,bid_ts FROM bid_features
        WHERE created_ts BETWEEN ? AND ? AND bid_ts<=? AND accept_ts IS NOT NULL ORDER BY accept_ts
    ''',(first-1800,last,last)):
        accepts[o].append((d,t,b))
    market=list(c.execute('''SELECT slot_start,zone,orders,drivers_in_feed FROM zone_demand
                             WHERE slot_start BETWEEN ? AND ? ORDER BY slot_start,zone''',(first-3600,last)))
    market_times=[x[0] for x in market]
    with path.open('w') as stream:
        for j,(r,s) in enumerate(zip(reference,shift_rows)):
            start,end,sid=s['shift_start'],s['shift_end'],s['shift_id']
            previous=-10**9
            for t,z,radius in c.execute('SELECT t,zone,radius FROM feed WHERE shift_id=? ORDER BY t,rowid',(sid,)):
                if t-previous<15:continue
                previous=t
                if z in zones:break
            assert z==r['zone'] and 0<=t-start<=300 and radius>0,(sid,t,start,z,r['zone'])
            initial=t
            available=orders[bisect_left(times,start-1800):bisect_right(times,end)]
            legacy_orders=[]
            for o in available:
                x=dict(id=str(o['order_id']),at=o['created_ts']-initial,to=o['to_zone'],
                       distance=o['trip_distance_m']/1000,duration=o['trip_duration_s'],price=o['passenger_price'])
                x['from']=o['from_zone']
                if o['cancel_ts'] is not None:x['cancelAt']=o['cancel_ts']-initial
                other=next((a for driver,a,b in accepts.get(o['order_id'],()) if driver!=s['driver_id'] and b<=end),None)
                if other is not None:x['competitorAt']=other-initial
                legacy_orders.append(x)
            demand=[dict(at=a-initial,zone=zone,orders=n,drivers=d) for a,zone,n,d in
                    market[bisect_left(market_times,start-3600):bisect_right(market_times,end)]]
            info=dict(shift=sid,driver=s['driver_id'],split=r['split'],day=int(r['day']),
                      hours=float(r['hours']),seeds=r['seeds'],initial=initial-start)
            scenario=dict(duration=end-initial,initialZone=z,initialZoneAt=0,radius=radius/1000,orders=legacy_orders,
                          demand=demand,distances=dist,zones=zones,bids=[],snapshots=[],sources=[],excludedZones=0)
            # The engine's historical samples are excluded from the comparison;
            # all three versions use the same independently reconstructed history.
            stream.write(json.dumps(dict(scenario=scenario,info=info,check=j==0),separators=(',',':'))+'\n')


def run_day(task):
    day,reference,work,node,engine=task
    c=db()
    inp,out=(work/f'{day}.{ext}' for ext in ('ndjson','json'))
    try:
        prepare_day(reference,c,inp)
    finally:
        c.close()
    subprocess.run([node,str(HARNESS),str(engine),str(inp),str(out),str(work)],check=True)
    answer=json.loads(out.read_text())
    assert answer['total']==len(reference)
    print('Compared day',day,flush=True)
    return answer


def main():
    replay=list(rows(OUT/'paired_replay.csv'))
    grouped=defaultdict(dict)
    for r in replay:
        if r['side']!='historical':continue
        info=grouped[int(r['day'])].setdefault(r['shift'],dict(r,seeds=[]))
        info['seeds'].append(int(r['seed']))
    with tempfile.TemporaryDirectory(prefix='legacy-comparison-',dir=WORK) as tmp:
        engine=Path(tmp)/'legacy-engine.ts'
        engine.write_bytes(subprocess.check_output(
            ['git','-C',str(ROOT/'boilerplate-fullstack'),'show',f'{LEGACY_COMMIT}:{LEGACY_FILE}']
        ))
        with ThreadPoolExecutor(max_workers=int(os.getenv('V2_WORKERS','4'))) as workers:
            outcomes=list(workers.map(run_day,((d,list(rs.values()),Path(tmp),node_executable(),engine)
                                              for d,rs in sorted(grouped.items()))))
    legacy=[row for x in outcomes for row in x['rows']]
    identifiers={(int(r['shift']),int(r['seed'])) for r in replay if r['side']=='historical'}
    for model in ('legacy_baseline','legacy_smart'):
        result=[(r['shift'],r['seed']) for r in legacy if r['system']==model]
        assert len(result)==len(identifiers) and set(result)==identifiers
    write(OUT/'legacy_replay.csv',legacy)
    dump(OUT/'legacy_verification.json',dict(
        source_commit=LEGACY_COMMIT,paired_shifts=len({s for s,_ in identifiers}),paired_scenarios=len(identifiers),
        per_seed_checks_against_original=sum(x['checked'] for x in outcomes)))


if __name__=='__main__':
    main()
