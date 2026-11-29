"""Shared paths and table helpers for the sequential search study."""
from pathlib import Path
from collections import defaultdict
from statistics import mean
import csv
import json
import math
import os
import sqlite3

OUT=Path(__file__).resolve().parents[1]
ROOT=OUT.parents[1]
WORK=Path(os.environ.get('OPTIMAL_WORK','/tmp/drivee-optimal'))
PRIOR=Path(os.environ.get('DRIVEE_WORK','/tmp/drivee-research'))
DATA=Path(os.environ.get('DRIVEE_DATA',ROOT/'drivee_case_data'/'data'))
DAY=86400
TRAIN=14*DAY
VALID=17*DAY
END=21*DAY

def connect():
    p=PRIOR/'analysis.sqlite'
    if not p.exists():
        raise SystemExit('Build the prior driver_efficiency research first (see README.md).')
    c=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True)
    c.row_factory=sqlite3.Row
    c.execute('PRAGMA temp_store=FILE')
    return c

def dump(name,obj,folder=OUT):
    (folder/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n')

def table(name,rows,folder=OUT):
    r=iter(rows)
    first=next(r,None)
    if first is None:raise ValueError(f'No data for {name}')
    with (folder/name).open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(first))
        w.writeheader()
        w.writerow(first)
        w.writerows(r)

def csvrows(name,folder=WORK):
    with (folder/name).open(newline='') as f: yield from csv.DictReader(f)

def paired(rows,threshold=0):
    """Intercept-only cluster sandwich, with shifts/seeds inside driver."""
    by=defaultdict(lambda:[0.,0])
    for d,v in rows:
        by[d][0]+=v
        by[d][1]+=1
    n=sum(v[1] for v in by.values()); G=len(by)
    x=sum(v[0] for v in by.values())/n
    s=math.sqrt(G/max(1,G-1)*sum((v[0]-v[1]*x)**2 for v in by.values()))/n
    return dict(effect=x,low95=x-1.95996398454*s,high95=x+1.95996398454*s,
                lower_one_sided95=x-1.64485362695*s,se=s,n=n,drivers=G,
                one_sided_p=0.5*math.erfc((x-threshold)/(math.sqrt(2)*s)) if s else float(x<=threshold))
