"""Attach streaming feed summaries and write the three final Parquet tables."""
import csv
from common import OUT, WORK, db, sql, write_csv
from parquet_lite import write

c=db()
c.executescript('DROP TABLE IF EXISTS feed_shift; CREATE TABLE feed_shift(shift_id INT,driver_id INT,snapshots INT,offers INT,unique_orders INT,first_feed INT,last_feed INT,first_zone TEXT,radius_m INT);')
with (WORK/'feed_shift.csv').open(newline='') as f:
    r=csv.reader(f)
    next(r)
    c.executemany('INSERT INTO feed_shift VALUES (?,?,?,?,?,?,?,?,?)',r)
c.execute('CREATE UNIQUE INDEX feed_shift_id ON feed_shift(shift_id,driver_id)')
c.commit()
sql(c,'03_aggregates.sql')
for name,order in [('shift_metrics','shift_id'),('driver_metrics','driver_id'),('zone_metrics','zone,day,hour')]:
    query=f'SELECT * FROM {name} ORDER BY {order}'
    cols=[x[0] for x in c.execute(query).description]
    logical=[]
    for col in cols:
        observed=c.execute(f'SELECT typeof({col}) t FROM {name} WHERE {col} IS NOT NULL GROUP BY t').fetchall()
        typs={x[0] for x in observed}
        t='s' if 'text' in typs else 'f' if 'real' in typs or not typs else 'i'
        logical.append((col,t))
    write(OUT/(name+'.parquet'),logical,c.execute(query))
    write_csv(name+'.csv',c.execute(query),WORK)
    print(name,c.execute(f'SELECT count(*) FROM {name}').fetchone()[0],flush=True)
