"""Build reproducible time indexes and attach sampled feed observations."""
import csv,sys
from common import db,WORK,epoch

c=db()
c.executescript('''
 PRAGMA journal_mode=OFF;
 DROP TABLE IF EXISTS cohort;
 CREATE TABLE cohort(shift_id INTEGER PRIMARY KEY);
 DROP TABLE IF EXISTS visibility;
 CREATE TABLE visibility(order_id INTEGER PRIMARY KEY,first INTEGER,last INTEGER,last_train INTEGER);
 DROP TABLE IF EXISTS feed;
 CREATE TABLE feed(shift_id INTEGER,t INTEGER,zone TEXT,radius INTEGER,ids TEXT,pickups TEXT);
 CREATE INDEX IF NOT EXISTS orders_time ON orders(created_ts);
 CREATE INDEX IF NOT EXISTS bids_time ON bid_features(bid_ts);
 CREATE INDEX IF NOT EXISTS notice_time ON smart_notifications(sent_ts);
''')
with (WORK/'cohort.csv').open(newline='') as f:
    c.executemany('INSERT INTO cohort VALUES (?)',((int(r['shift_id']),) for r in csv.DictReader(f)))
with (WORK/'order_visibility.csv').open(newline='') as f:
    rd=csv.reader(f); next(rd)
    c.executemany('INSERT INTO visibility VALUES(?,?,?,?)',rd)
with (WORK/'snapshots.csv').open(newline='') as f:
    rd=csv.reader(f);next(rd)
    c.executemany('INSERT INTO feed VALUES(?,?,?,?,?,?)',((s,epoch(t),z,r,o,p) for s,_,t,z,r,o,p in rd))
c.executescript('''
 CREATE INDEX feed_shift_time ON feed(shift_id,t);
 DROP TABLE IF EXISTS closes;
 CREATE TABLE closes AS SELECT order_id,min(accept_ts) first_win FROM bid_features WHERE win=1 GROUP BY order_id;
 CREATE UNIQUE INDEX close_order ON closes(order_id);
 CREATE INDEX IF NOT EXISTS notices_shift ON smart_notifications(shift_id,sent_ts);
''')
print('prepared',c.execute('SELECT count(*) FROM feed').fetchone()[0],flush=True)
