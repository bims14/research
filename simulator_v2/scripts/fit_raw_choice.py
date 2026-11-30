"""Fit order choice on raw, strictly earlier feed snapshots in the training period."""
from bisect import bisect_left
from itertools import groupby
import json

from common import DAY, TRAIN, WORK, db, dump
from model import MarketIndex, features, train_choice


def main():
    model = json.loads((WORK / "fitted.json").read_text())
    cases = []
    with db() as connection:
        shifts = connection.execute(
            "SELECT s.* FROM shifts s JOIN cohort USING(shift_id) WHERE shift_end<=? ORDER BY shift_start",
            (TRAIN,),
        )
        for day, group in groupby(shifts, lambda shift: shift["shift_start"] // DAY):
            index = MarketIndex(connection, day * DAY, min(TRAIN, (day + 1) * DAY + 14400), model["lookback"])
            for shift in group:
                sid = shift["shift_id"]
                frames = list(connection.execute(
                    "SELECT t,ids,pickups FROM feed WHERE shift_id=? AND t>=? AND t<? ORDER BY t,rowid",
                    (sid, shift["shift_start"], shift["shift_end"]),
                ))
                if not frames:
                    continue
                times = [row[0] for row in frames]
                bids = list(connection.execute(
                    "SELECT * FROM bid_features WHERE shift_id=? AND in_shift=1 ORDER BY bid_ts,bid_id", (sid,),
                ))
                busy = []
                for bid in bids:
                    if bid["win"]:
                        order = index.ids.get(bid["order_id"])
                        cancel = order[8] if order else None
                        end = bid["done_ts"] or cancel or shift["shift_end"]
                        busy.append((bid["accept_ts"], end))
                for bid in bids:
                    at = bid["bid_ts"]
                    if bid["source"] != "feed" or any(start <= at < end for start, end in busy):
                        continue
                    position = bisect_left(times, at) - 1
                    if position < 0 or at - times[position] > 60:
                        continue
                    observed_at, ids, distances = frames[position]
                    selected = None
                    options = []
                    for order_id, distance in zip(map(int, ids.split(";")) if ids else (),
                                                  map(int, distances.split(";")) if distances else ()):
                        order = index.ids.get(order_id)
                        if order is None or order[1] > observed_at or any(t is not None and t < at for t in order[8:10]):
                            continue
                        if order_id == bid["order_id"]:
                            selected = len(options)
                        options.append(features((order, distance), at))
                    if selected is not None and len(options) > 1:
                        cases.append((options, selected))
    coefficients = train_choice(cases)
    dump(WORK / "raw_choice.json", {"beta": coefficients, "cases": len(cases)})
    print(f"raw choice: {len(cases)} decisions; beta={coefficients}")


if __name__ == "__main__":
    main()
