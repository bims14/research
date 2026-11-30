"""Observed bidding behavior by context, without mixing in price interventions."""
from bisect import bisect_right
from collections import defaultdict

from evaluate import save
from prepare import read


def band(value, cuts):
    if value < 0:
        return "unknown"
    index = bisect_right(cuts, value)
    lower = cuts[index-1] if index else 0
    upper = cuts[index] if index < len(cuts) else "inf"
    return f"[{lower},{upper})"


def main():
    aggregates = defaultdict(lambda: [0, 0, 0, 0, 0.])
    for r in read("bid_features.csv"):
        v = {k: float(value) for k, value in r.items()}
        periods = ("training",) if v["day"] <= 14 else ("diagnostic",) if v["day"] >= 18 else ()
        segments = {
            "pickup_km": band(v["pickup"], (.5, 1, 2, 4)),
            "pickup_minutes_estimated": band(v["actual_pickup"]/60, (2, 4, 7, 12)),
            "passenger_price_rub": band(v["ask"], (200, 400, 700)),
            "trip_km": band(v["km"], (3, 6, 10)),
            "trip_minutes": band(v["trip"], (5, 10, 20, 40)),
            "order_age_minutes": band(v["age"], (.25, 1, 3, 10)),
            "hour_of_day": band(v["hour"], (6, 10, 16, 20)),
            "orders_to_supply": band(v["demand"]/max(1, v["supply"]), (.25, .5, 1, 2)),
            "prior_competing_bids": band(v["rivals"], (1, 2, 3)),
            "prior_min_competitor_to_passenger_price": band(v["rival_min"], (1, 1.1, 1.3, 1.6)),
            "prior_min_competitor_pickup_km": band(v["rival_pick"], (.5, 1, 3)),
            "destination_zone_encoded": str(int(v["dest"])),
            "hours_elapsed_in_shift": band(v["elapsed"], (.5, 1, 2, 4)),
            "driver_prior_markup": band(v["driver_prior"], (.1, .2, .35, .5)),
            "alternative_score_rub_per_hour": band(v["alternative"], (400, 800, 1200, 2400)),
        }
        for period in periods:
            for feature, bucket in segments.items():
                row = aggregates[period, "notification" if v["source"] else "feed", feature, bucket]
                row[0] += 1
                row[1] += v["markup"] > 0
                row[2] += v["win"]
                row[3] += v["done"]
                row[4] += v["markup"]
    save("bid_behavior_segments.csv", (
        dict(period=period, channel=channel, feature=feature, bucket=bucket, n=n, above_ask=raise_count/n,
             mean_markup=markup/n, win=win/n, done=done/n)
        for (period, channel, feature, bucket), (n, raise_count, win, done, markup) in sorted(aggregates.items())))


if __name__ == "__main__":
    main()
