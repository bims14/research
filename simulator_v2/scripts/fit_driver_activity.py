"""Estimate persistent differences in feed-bidding rates from training shifts."""
from bisect import bisect_left
from collections import defaultdict
import json

from common import TRAIN, WORK, db, dump
from model import action_keys, conditional, demand


def main():
    model = json.loads((WORK / "calibrated.json").read_text())
    counts = defaultdict(int)
    expected = defaultdict(float)
    with db() as connection:
        market = {(row[0], row[1]): row[2] / (1 + row[3]) for row in connection.execute(
            "SELECT zone,slot_start,orders,drivers_in_feed FROM zone_demand WHERE slot_start<?", (TRAIN,)
        )}
        shifts = connection.execute(
            "SELECT s.* FROM shifts s JOIN cohort USING(shift_id) WHERE shift_end<=?", (TRAIN,)
        )
        for shift in shifts:
            sid, driver = shift["shift_id"], shift["driver_id"]
            frames = []
            for t, zone, ids in connection.execute(
                "SELECT t,zone,ids FROM feed WHERE shift_id=? AND t>=? AND t<? ORDER BY t,rowid",
                (sid, shift["shift_start"], shift["shift_end"]),
            ):
                if not frames or t - frames[-1][0] >= 15:
                    frames.append((t, zone, ids.count(";") + 1 if ids else 0))
            bids, busy = [], []
            for b in connection.execute(
                "SELECT b.*,o.cancel_ts FROM bid_features b JOIN orders o USING(order_id) "
                "WHERE b.shift_id=? AND b.in_shift=1 ORDER BY b.bid_ts,b.bid_id", (sid,),
            ):
                if b["source"] == "feed":
                    bids.append(b["bid_ts"])
                if b["win"]:
                    busy.append((b["accept_ts"], b["done_ts"] or b["cancel_ts"] or shift["shift_end"]))
            for index, (t, zone, size) in enumerate(frames):
                if not size or any(start <= t < end for start, end in busy):
                    continue
                stop = frames[index + 1][0] if index + 1 < len(frames) else shift["shift_end"]
                stop = min([stop, *(start for start, _ in busy if t < start < stop)])
                rate = conditional(action_keys(zone, t, demand(market, zone, t), size),
                                   model["stats"]["action"], 45)
                expected[driver] += (stop - t) * rate
                counts[driver] += bisect_left(bids, stop) - bisect_left(bids, t)
    # Gamma-Poisson: Var(Y | expected) = expected + expected² / shape.
    variation = sum((counts[driver] - average) ** 2 - counts[driver]
                    for driver, average in expected.items())
    shape = sum(average ** 2 for average in expected.values()) / variation if variation > 0 else None
    factors = ({driver: (counts[driver] + shape) / (average + shape)
                for driver, average in expected.items()} if shape is not None else {})
    dump(WORK / "driver_activity.json", {"shape": shape, "factors": factors,
                                       "bids": sum(counts.values()), "expected_bids": sum(expected.values())})
    print(f"driver activity: {len(factors)} drivers, shape={shape}")


if __name__ == "__main__":
    main()
