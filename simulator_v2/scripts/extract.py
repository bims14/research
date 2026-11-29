"""Choose shifts before looking at outcomes; stream the same seven input tables."""
import csv,datetime as dt,os,random,subprocess,sys
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile
import shutil
from common import DATA,WORK,ROOT,epoch,DAY

buckets=defaultdict(list)
with (DATA/'shifts.csv').open() as f:
    for r in csv.DictReader(f):
        t,u=epoch(r['shift_start']),epoch(r['shift_end'])
        day=t//DAY
        lim=14 if day<14 else 17 if day<17 else 21
        if 900<=u-t<=14400 and u<=lim*DAY and 0<=day<21:
            buckets[day,t//14400%6].append(r)
rng=random.Random(191769)
with (WORK/'cohort.csv').open('w') as out:
    w=csv.DictWriter(out,fieldnames=['shift_id','driver_id','shift_start','shift_end','rides','earnings'])
    w.writeheader()
    for (day,h),pool in sorted(buckets.items()):
        w.writerows(rng.sample(pool,min(len(pool),26 if day<14 else 19 if day<17 else 27)))
src=Path(__file__).with_name('feed.cpp')
subprocess.run([os.getenv('CXX','g++'),'-O3','-std=c++20',str(src),'-o',str(WORK/'feed')],check=True)
with (WORK/'cohort.csv').open() as f: ids={r['shift_id'] for r in csv.DictReader(f)}
archive=os.getenv('DRIVEE_FEED_ZIP')
with (WORK/'snapshots.csv').open('wb') as out:
    if archive:
        with ZipFile(archive) as z,z.open('data/feed_snapshots.csv') as r:
            with subprocess.Popen([str(WORK/'feed'),str(WORK)],stdin=subprocess.PIPE,stdout=out) as child:
                shutil.copyfileobj(r,child.stdin,1<<20)
                child.stdin.close()
                if child.wait():sys.exit(child.returncode)
    else:
        with (DATA/'feed_snapshots.csv').open('rb') as r:
            subprocess.run([str(WORK/'feed'),str(WORK)],stdin=r,stdout=out,check=True)
