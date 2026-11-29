"""Locate bid losses with observed panels and an instrumented, unchanged replay."""
from bisect import bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from heapq import heappop
import json
import os
from unittest.mock import patch

import engine
from common import DAY, OUT, WORK, db, rows, write
from engine import Fitted, MarketIndex, Simulation, unit
from model import action_keys, demand


def add_time(counts, label, duration, book_size, fit, index, zone, at):
    counts[label + '_s'] += duration
    if book_size:
        counts[label + '_with_offers_s'] += duration
        counts[label + '_offer_s'] += duration * book_size
        market = demand(index.market, zone, at)
        counts[label + '_expected_bids'] += duration * fit.prob(
            'action', action_keys(zone, at, market, book_size)
        )


def historical(c, index, fit, shift, frames, raw_frames):
    counts = Counter()
    start, end = shift['shift_start'], shift['shift_end']
    sid = shift['shift_id']
    bids = list(c.execute('SELECT * FROM bid_features WHERE shift_id=? AND bid_ts>=? AND bid_ts<=? ORDER BY bid_ts,bid_id',
                          (sid, start, end)))
    wins = [b for b in bids if b['win']]
    pending = [(b['bid_ts'], b['accept_ts']) for b in wins]
    busy = []
    for b in wins:
        order = index.ids.get(b['order_id'])
        finish = b['done_ts']
        if finish is None:
            finish = order[8] if order and order[8] is not None else end
        if finish > b['accept_ts']:
            busy.append((b['accept_ts'], finish))

    times = [f[0] for f in frames]
    changes = {start, end, *(t for t in times if start < t < end)}
    changes.update(x for pair in busy for x in pair if start < x < end)
    changes.update(x for pair in pending for x in pair if start < x < end)
    changes = sorted(changes)
    for t, stop in zip(changes, changes[1:]):
        j = bisect_right(times, t) - 1
        label = 'busy' if any(a <= t < b for a, b in busy) else 'idle'
        if label == 'idle' and any(a <= t < b for a, b in pending):
            label = 'pending_known'
        if j < 0:
            counts['before_first_frame_s'] += stop - t
        else:
            _, zone, _, ids = frames[j]
            add_time(counts, label, stop - t, len(ids), fit, index, zone, t)

    raw_times = [f[0] for f in raw_frames]
    seen = set()
    for b in bids:
        if b['source'] != 'feed':
            seen.add(b['order_id'])
            continue
        t = b['bid_ts']
        j = bisect_right(times, t) - 1
        counts['feed_bids'] += 1
        raw_j = bisect_right(raw_times, t) - 1
        counts['bids_missing_order_in_raw_frame'] += raw_j < 0 or b['order_id'] not in raw_frames[raw_j][3]
        counts['bids_during_known_pending'] += any(a < t < stop for a, stop in pending)
        counts['bids_during_logged_trip'] += any(a <= t < stop for a, stop in busy)
        counts['bids_previously_tried_order'] += b['order_id'] in seen
        if j < 0:
            counts['bids_before_first_frame'] += 1
        else:
            counts['bids_empty_frame'] += not frames[j][3]
            counts['bids_missing_order_in_frame'] += b['order_id'] not in frames[j][3]
            counts['bids_gt60s_after_frame'] += t - times[j] > 60
        seen.add(b['order_id'])
    return counts


class ObservedSimulation(Simulation):
    def __init__(self, index, fit, shift, initial, seed):
        self.diagnostics = Counter()
        self.last_frame_size = 0
        self.last = initial[0]
        self.return_before_refresh = False
        self.previous_event = None
        self.diagnostics['before_first_frame_s'] = initial[0] - shift['shift_start']
        super().__init__(index, fit, shift, initial, seed)

    def advance(self, t):
        t = min(t, self.sh['shift_end'])
        duration = t - self.last
        phase = self.driver.phase
        if self.previous_event == 'done' and phase == 'idle' and self.frame_started!=self.last:
            self.return_before_refresh = True
        if self.frame_started==self.last:
            self.return_before_refresh = False
        if duration > 0:
            label = 'busy' if phase in ('pickup', 'trip') else phase
            size = len(self.current(self.last))
            if phase == 'idle':
                self.diagnostics['idle_frame_at_creation_offer_s'] += duration*self.last_frame_size
                self.diagnostics['idle_present_offer_s'] += duration*len(self.present)
                if self.frame_started is not None:
                    age=self.last-self.frame_started
                    cuts=(0,15,30,60,float('inf'))
                    for a,b in zip(cuts,cuts[1:]):
                        overlap=max(0,min(age+duration,b)-max(age,a))
                        if overlap:
                            self.diagnostics[f'idle_frame_age_{a}_s'] += overlap
                            self.diagnostics[f'idle_frame_age_{a}_offer_s'] += overlap*size
            if phase == 'idle' and not size:
                if self.return_before_refresh:
                    reason = 'return_before_refresh'
                elif not self.present:
                    reason = 'no_orders_shown'
                else:
                    reason = 'shown_orders_unusable'
                self.diagnostics['idle_empty_' + reason + '_s'] += duration
            add_time(self.diagnostics, label, duration, size, self.fit, self.index,
                     self.driver.zone, self.last)
            self.last = t

    def plan_feed(self, t):
        if self.driver.phase == 'idle':
            self.diagnostics['idle_plans'] += 1
            self.diagnostics['idle_plans_with_offers'] += bool(self.current(t))
        super().plan_feed(t)

    def push(self, t, kind, payload=None):
        super().push(t, kind, payload)
        if kind == 'feed_action' and t < self.sh['shift_end']:
            self.diagnostics['scheduled_feed_actions'] += 1

    def bid(self, t, o, d, source, offered=None, wave=None):
        if source == 'smartnotif':
            self.diagnostics['notice_bid_attempts'] += 1
            live = self.market.alive(o, t)
            if not live:
                self.diagnostics['notice_bid_order_closed'] += 1
            elif o[0] in self.driver.tried:
                self.diagnostics['notice_bid_already_tried'] += 1
            elif self.driver.phase=='trip' and not self.advance_pending and self.next_booking is None:
                self.diagnostics['notice_bid_advanced'] += 1
            elif self.driver.phase != 'idle':
                self.diagnostics['notice_bid_' + self.driver.phase] += 1
        super().bid(t, o, d, source, offered, wave)

    def run(self):
        original_show = self.exposure.show

        def observed_show(zone, radius, t):
            if self.driver.phase != 'idle':
                shown=original_show(zone,radius,t)
                self.last_frame_size=len(shown)
                return shown
            candidates, alive = 0, 0
            original_alive = self.market.alive

            def track_candidates(order, when):
                nonlocal candidates, alive
                candidates += 1
                available = original_alive(order, when)
                alive += available
                return available

            with patch.object(self.market, 'alive', track_candidates):
                shown = original_show(zone, radius, t)
            self.last_frame_size=len(shown)
            self.diagnostics['idle_refreshes'] += 1
            self.diagnostics['idle_refreshes_shown'] += len(shown)
            self.diagnostics['idle_refreshes_alive'] += alive
            if not shown:
                self.diagnostics['idle_empty_refreshes'] += 1
                if not self.index.zones.get(zone) or radius<=0:
                    reason = 'unmapped_zone_or_radius'
                else:
                    market = demand(self.index.market,zone,t)
                    target = self.fit.feed_size.draw(zone,radius,t,market,unit(self.seed,int(zone),t,32))
                    reason = ('empirical_zero' if not target else 'no_candidates' if not candidates
                              else 'all_closed' if not alive else 'live_candidates_unshown')
                self.diagnostics['idle_empty_refreshes_' + reason] += 1
            return shown

        def tracking_pop(queue):
            item = heappop(queue)
            self.advance(item[0])
            self.previous_event = item[2]
            return item

        with patch.object(engine, 'heappop', tracking_pop), patch.object(self.exposure, 'show', observed_show):
            result = super().run()
        self.advance(self.sh['shift_end'])
        assert self.diagnostics['notice_bid_advanced']==result['advance_notice_bids']
        self.diagnostics.update(feed_bids=result['feed_bids'], notice_bids=result['notice_bids'],
                                gross=result['gross'], bids=result['bids'])
        return self.diagnostics


def run_day(task):
    day, shifts = task
    c = db()
    model = json.loads((WORK/'calibrated.json').read_text())
    fit = Fitted(model)
    index = MarketIndex(c, (day-1)*DAY, max(x['shift_end'] for x in shifts), model['lookback'])
    totals = {'historical': Counter(), 'simulated': Counter()}
    reference = {(int(r['shift']), int(r['seed'])):r for r in rows(OUT/'paired_replay.csv')
                 if r['side']=='simulated' and int(r['day'])==day}
    for shift in shifts:
        sid = shift['shift_id']
        frames = []
        raw_frames = []
        last = -10000000
        for t,z,r,ids in c.execute('SELECT t,zone,radius,ids FROM feed WHERE shift_id=? ORDER BY t,rowid', (sid,)):
            frame = (t,z,r,set(map(int,ids.split(';'))) if ids else set())
            raw_frames.append(frame)
            if t-last>=15:
                frames.append(frame)
                last = t
        initial = next(frame[:3] for frame in frames if frame[1] in index.zones)
        totals['historical'].update(historical(c, index, fit, shift, frames, raw_frames))
        seed = 109
        sim = ObservedSimulation(index, fit, shift, initial, int(unit(seed,sid)*2**50)).run()
        for k in ('gross','bids','feed_bids','notice_bids'):
            assert sim[k] == int(reference[sid,seed][k]), (sid,k,sim[k],reference[sid,seed][k])
        totals['simulated'].update(sim)
    c.close()
    print('bid diagnosis day',day,'shifts',len(shifts),flush=True)
    return day,len(shifts),totals


if __name__ == '__main__':
    c = db()
    groups = defaultdict(list)
    shifts = [r for r in rows(OUT/'paired_replay.csv') if r['side']=='historical' and r['seed']=='109']
    for r in shifts:
        sh = c.execute('SELECT * FROM shifts WHERE shift_id=?',(int(r['shift']),)).fetchone()
        groups[int(r['day'])].append(dict(sh))
    c.close()
    with ProcessPoolExecutor(max_workers=int(os.getenv('V2_WORKERS','4'))) as pool:
        result = list(pool.map(run_day, sorted(groups.items())))
    write(OUT/'bid_rate_diagnostics.csv',
          (dict(day=day,shifts=n,side=side,metric=k,value=v)
           for day,n,totals in result for side,counts in totals.items() for k,v in sorted(counts.items())))
