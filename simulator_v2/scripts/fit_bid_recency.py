"""Estimate feed-bid intensity conditional on elapsed time since the last bid."""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter

from common import TRAIN, WORK, db, dump
from model import Totals, action_keys, demand, key


RECENCY_EDGES = (5, 15, 30, 60, 120, 300)


def recency_keys(zone, time, market, size, elapsed):
    ctx = action_keys(zone, time, market, size)
    group = "first" if elapsed is None else bisect_right(RECENCY_EDGES, elapsed)
    prefix = key("recency", group)
    return (prefix, *(key(prefix, context) for context in ctx))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clock", choices=("bid", "trip"), default="bid")
    clock_source = parser.parse_args().clock
    stats = Totals()
    with db() as connection:
        market = {(row[0], row[1]): row[2] / (1 + row[3]) for row in connection.execute(
            "SELECT zone,slot_start,orders,drivers_in_feed FROM zone_demand WHERE slot_start<?", (TRAIN,)
        )}
        for shift in connection.execute(
            "SELECT s.* FROM shifts s JOIN cohort USING(shift_id) WHERE shift_end<=?", (TRAIN,)
        ):
            sid, end = shift["shift_id"], shift["shift_end"]
            frames = []
            for t, zone, ids in connection.execute(
                "SELECT t,zone,ids FROM feed WHERE shift_id=? AND t>=? AND t<? ORDER BY t,rowid",
                (sid, shift["shift_start"], end),
            ):
                if not frames or t - frames[-1][0] >= 15:
                    frames.append((t, zone, ids.count(";") + 1 if ids else 0))
            if not frames:
                continue
            bids = list(connection.execute(
                "SELECT b.bid_ts,b.source,b.win,b.accept_ts,coalesce(b.done_ts,o.cancel_ts,?),b.done_ts "
                "FROM bid_features b JOIN orders o USING(order_id) "
                "WHERE b.shift_id=? AND b.in_shift=1 ORDER BY b.bid_ts,b.bid_id", (end, sid),
            ))
            clock = ([b[0] for b in bids] if clock_source == "bid"
                     else sorted(b[5] for b in bids if b[5] is not None and b[5] < end))
            feed_bids = Counter(b[0] for b in bids if b[1] == "feed")
            busy = [(accept, finish) for _, _, won, accept, finish, _ in bids if won]
            frame_times = [f[0] for f in frames]
            first = frame_times[0]
            edges = sorted(t for t in {end, *frame_times, *clock, *feed_bids,
                                       *(bid + edge for bid in clock for edge in RECENCY_EDGES),
                                       *(t for span in busy for t in span),
                                       *range((first // 900 + 1) * 900, end, 900)} if first <= t <= end)
            for t, stop in zip(edges, edges[1:]):
                if any(start <= t < finish for start, finish in busy):
                    continue
                _, zone, size = frames[bisect_right(frame_times, t)-1]
                if not size:
                    continue
                prior = bisect_right(clock, t)-1
                state = demand(market, zone, t)
                keys = recency_keys(zone, t, state, size, t-clock[prior] if prior >= 0 else None)
                stats.add(keys, 0, stop-t)
                if feed_bids[t]:
                    prior = (bisect_left(clock, t) if clock_source == "bid" else bisect_right(clock, t))-1
                    keys = recency_keys(zone, t, state, size, t-clock[prior] if prior >= 0 else None)
                    for context in ("*", *keys):
                        stats[context][1] += feed_bids[t]
    name = "bid_recency" if clock_source == "bid" else "after_trip"
    dump(WORK / f"{name}.json", stats)
    print(f"{name}: {int(stats['*'][1])} attempts over {int(stats['*'][0])} seconds")


if __name__ == "__main__":
    main()
