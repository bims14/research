"""Estimate observable changes of zone between snapshots during free search."""
from collections import Counter, defaultdict

from common import TRAIN, WORK, db, dump
from model import Totals, band, key


def movement_context(zone, time):
    return zone, key(zone, band(time))


def main():
    rates = Totals()
    destinations = defaultdict(Counter)
    with db() as connection:
        zones = {row[0] for row in connection.execute("SELECT DISTINCT zone_a FROM zone_distances")}
        shifts = connection.execute(
            "SELECT s.* FROM shifts s JOIN cohort USING(shift_id) WHERE shift_end<=?", (TRAIN,)
        )
        for shift in shifts:
            sid = shift["shift_id"]
            busy = [
                (row[0], row[1])
                for row in connection.execute(
                    "SELECT b.bid_ts,coalesce(b.done_ts,o.cancel_ts,?) "
                    "FROM bid_features b LEFT JOIN orders o USING(order_id) "
                    "WHERE b.shift_id=? AND b.win=1",
                    (shift["shift_end"], sid),
                )
            ]
            frames = connection.execute(
                "SELECT t,zone FROM feed WHERE shift_id=? AND t>=? AND t<? ORDER BY t,rowid",
                (sid, shift["shift_start"], shift["shift_end"]),
            )
            previous = None
            for at, zone in frames:
                if previous:
                    t, source = previous
                    seconds = at - t
                    if (0 < seconds <= 120 and zone in zones and source in zones
                            and not any(start <= at and t < end for start, end in busy)):
                        moved = source != zone
                        contexts = movement_context(source, t)
                        rates.add(contexts, moved / seconds, seconds)
                        if moved:
                            for context in contexts:
                                destinations[context][zone] += 1
                previous = at, zone
    dump(WORK / "idle_movement.json", {"rates": rates, "destinations": destinations})
    print(f"{int(rates['*'][1])} observed changes over {int(rates['*'][0])} seconds")


if __name__ == "__main__":
    main()
