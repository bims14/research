"""Import the six rectangular tables. The large feed is processed separately."""
import csv
from collections import Counter
from common import DATA, SCHEMAS, db, sql, spec, stamp, ts, write_json, WORK

c = db()
c.executescript('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;')
cast = {'i': int, 'f': float, 't': ts, 's': str}
types = {'i': 'INTEGER', 'f': 'REAL', 't': 'INTEGER', 's': 'TEXT'}
audit = {}
for name in SCHEMAS:
    if name == 'feed_snapshots':
        continue
    schema = spec(name)
    cols = [key for key, _ in schema]
    c.execute(f'DROP TABLE IF EXISTS {name}')
    c.execute(f'CREATE TABLE {name} (' + ','.join(f'{key} {types[t]}' for key,t in schema) + ')')
    header, n, nulls, inversions, prior = None, 0, Counter(), Counter(), {}
    date_cols = [i for i, (_, t) in enumerate(schema) if t == 't']
    with (DATA / (name + '.csv')).open(encoding='utf-8-sig', newline='') as f:
        reader = csv.reader(f)
        header = next(reader)
        if header != cols:
            raise ValueError((name, header, cols))
        def rows():
            global n
            for raw in reader:
                if len(raw) != len(schema):
                    raise ValueError((name, reader.line_num, 'CSV width'))
                row = tuple(cast[t](v) if v != '' else None for v,(_,t) in zip(raw,schema))
                for i,k in enumerate(cols):
                    if row[i] is None:
                        nulls[k] += 1
                for i in date_cols:
                    if row[i] is not None:
                        inversions[cols[i]] += int(i in prior and row[i] < prior[i])
                        prior[i] = row[i]
                n += 1
                yield row
        c.executemany(f'INSERT INTO {name} VALUES (' + ','.join('?' * len(cols)) + ')', rows())
    c.commit()
    ranges = {}
    for k,t in schema:
        if t in 'ift':
            lo,hi,avg = c.execute(f'SELECT min({k}),max({k}),avg({k}) FROM {name}').fetchone()
            ranges[k] = [stamp(lo), stamp(hi)] if t == 't' else [lo, hi, avg]
    full = ','.join(cols)
    dup = c.execute(f'SELECT coalesce(sum(n-1),0) FROM (SELECT count(*) n FROM {name} GROUP BY {full} HAVING n>1)').fetchone()[0]
    audit[name] = dict(rows=n, columns=dict(schema), nulls={x:nulls[x] for x in cols}, full_duplicates=dup, ranges=ranges, descents=dict(inversions))
    print(name,n,dup,flush=True)
write_json('rectangular_audit.json',audit,WORK)
sql(c,'01_features.sql')
print('base features ready',flush=True)
