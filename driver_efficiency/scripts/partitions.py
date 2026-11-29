"""Write derived, day-partitioned bid features, without copying source CSVs."""
from common import WORK, db
from parquet_lite import write

c=db()
schema=[('bid_id','i'),('shift_id','i'),('driver_id','i'),('order_id','i'),('bid_ts','i'),
        ('source','s'),('bid_price','i'),('pickup_m','i'),('age_s','i'),('pressure','f'),
        ('win','i'),('completed','i')]
columns=','.join(n for n,_ in schema)
for day in range(21):
    p=WORK/'partitions'/'bid_features'/f'day=2025-12-{day+1:02d}'
    p.mkdir(parents=True,exist_ok=True)
    rows=c.execute(f'SELECT {columns} FROM bid_features WHERE day=? ORDER BY bid_ts,bid_id',(day,))
    write(p/'part-0.parquet',schema,rows)
print('Wrote twenty-one derived bid feature partitions in',WORK)
