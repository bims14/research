"""Estimate how many offers the historical feed shows in each context."""
import json
from collections import Counter, defaultdict

from common import TRAIN, WORK, db, dump
from model import demand, feed_size_keys

c = db()
market = {(z,t): orders/(1+drivers) for z,t,orders,drivers in c.execute(
    'SELECT zone,slot_start,orders,drivers_in_feed FROM zone_demand WHERE slot_start<?', (TRAIN,)
)}
zones = {z for z, in c.execute('SELECT DISTINCT zone_a FROM zone_distances')}
histograms = defaultdict(Counter)
previous_shift = None
sampled_at = 0
for sid,t,z,radius,ids in c.execute('''
    SELECT f.shift_id,t,zone,radius,ids FROM feed f
    JOIN shifts s ON s.shift_id=f.shift_id
    WHERE s.shift_end<=? AND t BETWEEN s.shift_start AND s.shift_end
    ORDER BY f.shift_id,t,f.rowid
''', (TRAIN,)):
    if z not in zones or radius<=0 or (sid==previous_shift and t-sampled_at<15):
        continue
    previous_shift = sid
    sampled_at = t
    size = len(set(ids.split(';'))) if ids else 0
    for context in feed_size_keys(z,radius,t,demand(market,z,t)):
        histograms[context][size] += 1

# Pool rare contexts into the next broader context.
model_path = WORK/'fitted.json'
model = json.loads(model_path.read_text())
model['feed_size'] = {context: dict(counts) for context,counts in histograms.items()
                      if context=='*' or sum(counts.values())>=30}
model['counts']['feed_size_train_panels'] = sum(histograms['*'].values())
dump(model_path,model)
print('Fitted feed size',model['counts']['feed_size_train_panels'],'snapshots',len(model['feed_size']),'contexts',flush=True)
