"""Locations, text schemas and shared CSV/SQLite utilities."""
import csv
import datetime as dt
import json
import os
import sqlite3
from pathlib import Path

OUT = Path(__file__).resolve().parents[1]
ROOT = OUT.parents[1]
DATA = Path(os.environ.get('DRIVEE_DATA', ROOT / 'drivee_case_data' / 'data'))
WORK = Path(os.environ.get('DRIVEE_WORK', '/tmp/drivee-research'))
BASE = dt.datetime(2025, 12, 1)
SCHEMAS = {
 'shifts': 'shift_id:i driver_id:i shift_start:t shift_end:t rides:i earnings:i',
 'orders': 'order_id:i created_ts:t from_zone:s to_zone:s trip_distance_m:i trip_duration_s:i passenger_price:i recommended_price:i status:s final_price:i cancel_ts:t',
 'bids': 'order_id:i driver_id:i shift_id:i bid_ts:t source:s bid_price:i pickup_m:i pickup_s:i outcome:s accept_ts:t done_ts:t',
 'smart_notifications': 'shift_id:i driver_id:i order_id:i sent_ts:t reaction_ts:t status:s driver_zone:s price:i pickup_m:i wave:i',
 'zone_demand': 'zone:s slot_start:t orders:i rides:i cancelled_no_driver:i avg_passenger_price:f drivers_in_feed:i drivers_with_bids:i',
 'zone_distances': 'zone_a:s zone_b:s distance_km:f',
 'feed_snapshots': 'shift_id:i driver_id:i ts:t driver_zone:s radius_m:i order_ids:s pickup_m:s',
}

def spec(name):
    return [tuple(pair.split(':')) for pair in SCHEMAS[name].split()]

def ts(s):
    return int((dt.datetime.fromisoformat(s) - BASE).total_seconds()) if s else None

def stamp(s):
    return (BASE + dt.timedelta(seconds=s)).isoformat(sep=' ') if s is not None else None

def db():
    WORK.mkdir(exist_ok=True, parents=True)
    c = sqlite3.connect(WORK / 'analysis.sqlite')
    c.row_factory = sqlite3.Row
    c.executescript('PRAGMA cache_size=-64000; PRAGMA temp_store=FILE;')
    return c

def sql(c, name):
    c.executescript((OUT / 'sql' / name).read_text())

def write_json(name, obj, folder=OUT):
    (folder / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + '\n')

def write_csv(name, rows, folder=OUT, cols=None):
    data = iter(rows)
    first = next(data, None)
    cols = cols or (list(first.keys()) if first is not None else [])
    with (folder / name).open('w', newline='') as f:
        w = csv.writer(f)
        w.writerow(cols)
        if first is not None:
            w.writerow([first[k] for k in cols])
        for row in data:
            w.writerow([row[k] for k in cols])
