from pathlib import Path
import csv,datetime as dt,json,os,sqlite3
OUT=Path(__file__).resolve().parents[1]
ROOT=OUT.parents[1]
DATA=Path(os.environ.get('DRIVEE_DATA',ROOT/'drivee_case_data/data'))
WORK=Path(os.environ.get('V2_WORK','/tmp/drivee-v2'))
WORK.mkdir(parents=True,exist_ok=True)
DAY=86400
TRAIN=14*DAY
VALID=17*DAY
END=21*DAY
BASE=dt.datetime(2025,12,1)
def epoch(s):
    return int((dt.datetime.fromisoformat(s)-BASE).total_seconds())
def db():
    c=sqlite3.connect(WORK/'analysis.sqlite')
    c.row_factory=sqlite3.Row
    c.executescript('PRAGMA cache_size=-48000; PRAGMA temp_store=FILE;')
    return c
def rows(p):
    with p.open(newline='') as f: yield from csv.DictReader(f)
def write(p,rs):
    rs=iter(rs)
    first=next(rs)
    with p.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(first));w.writeheader();w.writerow(first);w.writerows(rs)
def dump(p,x):
    p.write_text(json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
