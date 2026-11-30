"""Fit a joint distribution of pickup and trip duration from completed trips."""
from bisect import bisect_right
import random

from common import TRAIN, WORK, db, dump
from model import Samples, key, pickup_bin


def trip_context(duration, pickup):
    duration_group = bisect_right((360, 900, 1200), duration)
    return key(duration_group, pickup_bin(pickup)), str(duration_group)


def main():
    samples = Samples(random.Random(3090), cap=1200)
    count = 0
    with db() as connection:
        for pickup_s, ride_s, duration, pickup in connection.execute(
            "SELECT pickup_s,done_ts-accept_ts-pickup_s,trip_duration_s,pickup_m "
            "FROM bid_features WHERE in_shift=1 AND completed=1 AND done_ts<? AND "
            "pickup_s>=0 AND pickup_m>=0 AND trip_duration_s>0 AND done_ts>accept_ts+pickup_s "
            "ORDER BY bid_ts,bid_id", (TRAIN,),
        ):
            for context in trip_context(duration, pickup):
                samples.add(context, [pickup_s, ride_s/duration])
            count += 1
    dump(WORK / "trip_duration.json", {"samples": samples, "count": count})
    print(f"joint trip durations: {count} completed trips")


if __name__ == "__main__":
    main()
