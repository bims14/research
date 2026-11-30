"""Describe complete historical diagnostic shifts separately from pricing scenarios."""
from collections import defaultdict
from statistics import mean, median

from evaluate import save
from prepare import DAY, connect


def main():
    c = connect()
    c.execute("CREATE INDEX IF NOT EXISTS bidding_shift ON bids(shift_id,bid_ts)")
    shifts = {r["shift_id"]: r for r in c.execute(
        "SELECT * FROM shifts WHERE shift_start>=? AND shift_end<=? AND shift_end>shift_start",
        (17*DAY, 21*DAY))}
    bids = defaultdict(list)
    for r in c.execute("""SELECT b.*,o.trip_duration_s FROM bids b JOIN shifts s USING(shift_id)
        JOIN orders o USING(order_id)
        WHERE s.shift_start>=? AND s.shift_end<=? AND s.shift_end>s.shift_start
          AND b.bid_ts>=s.shift_start AND b.bid_ts<s.shift_end ORDER BY b.bid_ts""", (17*DAY, 21*DAY)):
        bids[r["shift_id"]].append(r)
    revenue, shift_rph, hours, rides, first_awards = [], [], [], [], []
    total_bids = total_wins = total_skip = total_done = 0
    pickup = 0.
    for key, shift in shifts.items():
        events = bids[key]
        won = [r for r in events if r["accept_ts"] is not None and r["accept_ts"] <= shift["shift_end"]]
        done = [r for r in won if r["outcome"] == "done" and r["done_ts"] is not None
                and r["done_ts"] <= shift["shift_end"]]
        gross = sum(r["bid_price"] for r in done)
        h = (shift["shift_end"]-shift["shift_start"])/3600
        revenue.append(gross)
        shift_rph.append(gross/h)
        hours.append(h)
        rides.append(len(done))
        if won:
            first_awards.append(min(r["accept_ts"] for r in won) - shift["shift_start"])
        total_bids += len(events)
        total_wins += len(won)
        total_skip += sum(r["outcome"].lower().startswith("cancel") for r in won)
        total_done += len(done)
        pickup += sum(r["pickup_m"]/1000 for r in done if r["pickup_m"] is not None)
    n = len(shifts)
    save("factual_shift_metrics.csv", [dict(n_shifts=n, drivers=len({r["driver_id"] for r in shifts.values()}),
         gross_per_shift=mean(revenue), gross_per_online_hour=sum(revenue)/sum(hours),
         median_shift_rph=median(shift_rph), recorded_earnings_per_shift=mean(r["earnings"] for r in shifts.values()),
         bids_per_shift=total_bids/n, wins_per_bid=total_wins/total_bids, done_per_win=total_done/total_wins,
         failed_bids_per_shift=(total_bids-total_wins)/n, rides_per_shift=mean(rides),
         zero_ride_share=rides.count(0)/n, pickup_km_per_shift=pickup/n, mean_completed_fare=sum(revenue)/total_done,
         win_without_done_per_win=(total_wins-total_done)/total_wins, cancel_outcome_per_win=total_skip/total_wins,
         median_seconds_to_first_win_among_shifts_with_win=median(first_awards))])


if __name__ == "__main__":
    main()
