"""Prepare chronological price and bid feature matrices from the audited CSV schema."""
import csv
import json
import math
import os
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

OUT = Path(__file__).resolve().parents[1]
WORK = Path(os.environ["DRIVEE_WORK"])
DAY = 86400


def read(name):
    with (WORK / name).open(newline="") as file:
        yield from csv.DictReader(file)


def write(name, rows):
    rows = iter(rows)
    first = next(rows)
    with (WORK / name).open("w", newline="") as file:
        writer = csv.DictWriter(file, list(first))
        writer.writeheader()
        writer.writerow(first)
        writer.writerows(rows)


def connect():
    import sqlite3
    database = sqlite3.connect(WORK / "analysis.sqlite")
    database.row_factory = sqlite3.Row
    return database


def quantiles(values):
    ordered = sorted(values)
    return dict(n=len(ordered), **{f"p{p}": ordered[round((len(ordered)-1)*p/100)] for p in (5, 25, 50, 75, 95, 99)})


def prepare():
    c = connect()
    c.executescript("""
    CREATE INDEX IF NOT EXISTS bidding_order ON bids(order_id,bid_ts);
    CREATE INDEX IF NOT EXISTS bidding_notice ON smart_notifications(shift_id,order_id,sent_ts);
    """)
    feed = {int(r["bid_id"]): r for r in read("feed_features.csv")}
    assert all(0 < int(f["feed_age"]) <= 60 for f in feed.values())
    market = {(r["zone"], r["slot_start"]): (r["orders"], r["drivers_in_feed"])
              for r in c.execute("SELECT * FROM zone_demand")}
    distances = {(r["zone_a"], r["zone_b"]): r["distance_km"] for r in c.execute("SELECT * FROM zone_distances")}
    def conditions(zone, at):
        d, s = market.get((zone, at//900*900-900), (-1, -1))
        return dict(hour=at//3600%24, dow=at//DAY%7, demand=d, supply=s)

    price_ratios = defaultdict(list)
    price_steps = defaultdict(Counter)
    missing_prices = Counter()
    order_total = 0
    zone_numbers = {z: i for i, z in enumerate(sorted({z for z, _ in distances} | {"other"}))}
    def orders():
        nonlocal order_total
        for r in c.execute("SELECT * FROM orders"):
            order_total += 1
            p, rec, final = r["passenger_price"], r["recommended_price"], r["final_price"]
            if rec and rec > 0:
                price_ratios["passenger_over_recommended"].append(p / rec)
            else:
                missing_prices["nonpositive_or_missing_recommended"] += 1
            for name, value in (("passenger", p), ("recommended", rec), ("final", final)):
                if value is not None:
                    price_steps[name][value % 10] += 1
            if final is not None and final > 0:
                price_ratios["final_over_passenger"].append(final / p)
            else:
                missing_prices["nonpositive_or_missing_final"] += 1
            if rec and rec > 0 and r["order_id"] % 5 == 0:
                at = r["created_ts"]
                yield dict(day=at//DAY+1, target=rec, km=r["trip_distance_m"]/1000, trip=r["trip_duration_s"]/60,
                           origin=zone_numbers.get(r["from_zone"], 0), dest=zone_numbers.get(r["to_zone"], 0),
                           **conditions(r["from_zone"], at))
    write("price_features.csv", orders())
    profiles = {}
    daily_driver = defaultdict(dict)
    for r in c.execute("""SELECT driver_id,bid_ts/86400 day,count(*) n,
        sum(CAST(b.bid_price AS REAL)/o.passenger_price-1) markup
        FROM bids b JOIN orders o USING(order_id) WHERE b.bid_ts<? GROUP BY driver_id,day""", (14*DAY,)):
        daily_driver[r["driver_id"]][r["day"]] = (r["n"], r["markup"])
    for driver, days in daily_driver.items():
        n, total = 0, 0.
        for day in range(21):
            profiles[driver, day] = total/(n+30)
            new_count, markup = days.get(day, (0, 0))
            n, total = n+new_count, total+markup
    by_driver = defaultdict(list)
    by_order = Counter()
    by_segment = defaultdict(lambda: [0, 0, 0, 0, 0.])
    audit = Counter()
    outcomes = Counter()
    increments = Counter()
    def bids():
        current_order = None
        pending_at = []
        previous = []
        last_ts = None
        query = """SELECT b.rowid bid_id,b.*,o.created_ts,o.from_zone,o.to_zone,o.trip_distance_m,o.trip_duration_s,
          o.passenger_price,o.recommended_price,o.final_price,s.shift_start,s.shift_end,
          (SELECT n.wave FROM smart_notifications n WHERE n.shift_id=b.shift_id AND n.order_id=b.order_id
            AND n.sent_ts<b.bid_ts ORDER BY n.sent_ts DESC LIMIT 1) wave
          FROM bids b JOIN orders o USING(order_id) JOIN shifts s USING(shift_id)
          ORDER BY b.order_id,b.bid_ts,b.rowid"""
        for r in c.execute(query):
            at, order = r["bid_ts"], r["order_id"]
            if order != current_order:
                previous, pending_at, last_ts = [], [], None
                current_order = order
            if at != last_ts:
                previous.extend(pending_at)
                pending_at = []
                last_ts = at
            observed = [x for x in previous if x["driver_id"] != r["driver_id"]]
            pending_at.append(r)
            p, bid, rec = r["passenger_price"], r["bid_price"], r["recommended_price"]
            ratio = bid/p
            price_ratios["bid_over_passenger"].append(ratio)
            if rec and rec > 0:
                price_ratios["bid_over_recommended"].append(bid/rec)
            else:
                missing_prices["bids_without_positive_recommended"] += 1
            price_steps["bid"][bid % 10] += 1
            increments[bid-p] += 1
            at_day = at//DAY+1
            win = r["accept_ts"] is not None
            done = r["outcome"] == "done"
            outcomes[r["outcome"]] += 1
            audit["done_equals_final_price"] += done and r["final_price"] == bid
            audit["done_with_final_price"] += done and r["final_price"] is not None
            audit["done_without_win"] += done and not win
            audit["winning_bids"] += win
            audit["prior_competition"] += bool(observed)
            audit["winner_cheapest_in_prior_observed"] += win and bool(observed) and bid <= min(x["bid_price"] for x in observed)
            audit["winners_with_prior"] += win and bool(observed)
            frame = feed.get(r["bid_id"], {})
            audit["linked_feed_frames"] += bool(frame)
            audit["linked_selected_feed_orders"] += r["source"] == "feed" and frame.get("order_in_feed") == "1"
            audit["smart_notifications_linked"] += r["source"] == "smartnotif" and r["wave"] is not None
            by_order[order] += 1
            by_driver[r["driver_id"]].append(ratio-1)
            segment = (
                r["source"], ("unknown" if r["pickup_m"] is None else "close" if r["pickup_m"] <= 1000 else "far"),
                "short" if r["trip_duration_s"] <= 600 else "long",
                "early" if at-r["shift_start"] < 3600 else "later",
                "prior_rival" if observed else "no_prior_rival",
                "alternative" if float(frame.get("alternative_rph", 0)) >= 800 else "low_or_missing_alternative",
            )
            for i, value in enumerate(segment):
                g = by_segment[i, value]
                g[0] += 1
                g[1] += bid == p
                g[2] += win
                g[3] += done
                g[4] += ratio-1
            # Avoid unknown outcomes around split boundaries, for both numerator and denominator.
            cutoff = (14 if at_day <= 14 else 16 if at_day <= 16 else 17 if at_day == 17 else 21)*DAY
            if not 0 <= at < cutoff-21600 or any(r[k] is not None and r[k]>=cutoff for k in ("accept_ts","done_ts")):
                audit["boundary_rows_excluded"] += 1
                continue
            origin = r["from_zone"]
            dist = distances.get((frame.get("driver_zone"), origin), -1)
            wait = r["accept_ts"]-at if win else -1
            complete_time = r["done_ts"]-r["accept_ts"] if done and win and r["done_ts"] is not None else -1
            yield dict(day=at_day, win=int(win), done=int(done), bid_id=r["bid_id"], driver=r["driver_id"],
                shift=r["shift_id"], source=int(r["source"]=="smartnotif"), ask=p, rec=rec or 0, bid=bid,
                markup=ratio-1, km=r["trip_distance_m"]/1000, trip=r["trip_duration_s"]/60,
                pickup=r["pickup_m"]/1000 if r["pickup_m"] is not None else -1,
                age=(at-r["created_ts"])/60, elapsed=(at-r["shift_start"])/3600,
                origin=zone_numbers.get(origin, 0), dest=zone_numbers.get(r["to_zone"], 0),
                rivals=len(observed), rival_min=min((x["bid_price"] for x in observed), default=-1)/p,
                rival_median=median([x["bid_price"] for x in observed])/p if observed else -1,
                rival_pick=min((x["pickup_m"] for x in observed if x["pickup_m"] is not None),default=-1000)/1000,
                zone_km=dist, feed_size=int(frame.get("feed_size", -1)), alternative=float(frame.get("alternative_rph", -1)),
                wave=r["wave"] or 0, driver_prior=profiles.get((r["driver_id"], at_day-1), 0),
                wait=wait, actual_pickup=r["pickup_s"] if r["pickup_s"] is not None else -1,
                cycle=complete_time, **conditions(origin, at))
    write("bid_features.csv", bids())
    result = dict(orders=order_total, ratios={name:quantiles(values) for name,values in price_ratios.items()},
        steps={name:dict(counts) for name,counts in price_steps.items()}, missing_prices=dict(missing_prices),
        top_bid_increments=increments.most_common(20),
        outcomes=dict(outcomes), audit=dict(audit), covered_orders=len(by_order), multiple_bid_orders=sum(n>1 for n in by_order.values()),
        observed_bids_per_order=dict(Counter(by_order.values())), drivers=len(by_driver),
        driver_markup_median=quantiles([median(values) for values in by_driver.values() if len(values)>=30]),
        segments=[dict(segment=i, level=value, n=g[0], passenger=g[1]/g[0], win=g[2]/g[0], done=g[3]/g[0],
                       average_markup=g[4]/g[0]) for (i,value),g in sorted(by_segment.items())])
    (OUT / "observed_price.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n")
    print("Prepared", order_total, "orders and", sum(outcomes.values()), "bids", flush=True)


if __name__ == "__main__":
    prepare()
