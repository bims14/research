"""Check full and source-only auction predictions on observed validation bids."""
from collections import defaultdict
import json
import math

from common import DAY, TRAIN, VALID, WORK, db, write
from model import auction_keys, conditional, demand


def main():
    model = json.loads((WORK / "calibrated.json").read_text())
    counts = defaultdict(lambda: [0, 0, 0., 0., 0.])
    with db() as connection:
        market = {(z, t): orders / (1 + drivers) for z, t, orders, drivers in connection.execute(
            "SELECT zone,slot_start,orders,drivers_in_feed FROM zone_demand"
        )}
        bids = connection.execute(
            """SELECT b.* FROM bid_features b JOIN orders o USING(order_id)
               LEFT JOIN closes q USING(order_id)
               WHERE bid_ts>=? AND bid_ts<? AND in_shift=1 AND age_s>=0
               AND b.passenger_price>0 AND pickup_m>=0
               AND (first_win IS NULL OR first_win>=bid_ts)
               AND (cancel_ts IS NULL OR cancel_ts>=bid_ts)""",
            (TRAIN, VALID-DAY//4),
        )
        for bid in bids:
            t, zone = bid["bid_ts"], bid["from_zone"]
            order = (bid["order_id"], bid["created_ts"], zone, bid["to_zone"], bid["passenger_price"])
            keys = auction_keys(order, bid["source"], t, bid["pickup_m"], bid["bid_price"], demand(market, zone, t))
            outcomes = [("win", bid["win"])]
            if bid["win"]:
                outcomes.append(("complete", bid["completed"]))
            for group, outcome in outcomes:
                for variant, context in (("full", keys), ("source_only", keys[:1])):
                    estimate = conditional(context, model["stats"][group], model["smoothing"][group])
                    probability = max(1e-6, min(1-1e-6, estimate))
                    row = counts[group, variant]
                    row[0] += 1
                    row[1] += outcome
                    row[2] += probability
                    row[3] += (probability-outcome)**2
                    row[4] -= math.log(probability if outcome else 1-probability)
    write(WORK / "refinement-auction-observed.csv", [
        dict(group=group, variant=variant, n=n, actual=outcomes/n, forecast=p/n, brier=brier/n, log_loss=loss/n)
        for (group, variant), (n, outcomes, p, brier, loss) in counts.items()
    ])


if __name__ == "__main__":
    main()
