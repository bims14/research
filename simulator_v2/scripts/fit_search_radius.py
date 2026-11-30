"""Fit the next radius from successive training snapshots of the same shift."""
from collections import Counter, defaultdict
from itertools import groupby

from common import TRAIN, WORK, db, dump
from model import band, dist_bin, key


def radius_context(zone, time, radius):
    group = dist_bin(radius)
    return (str(group), key(group, zone), key(group, zone, band(time)))


def main():
    histograms = defaultdict(Counter)
    with db() as connection:
        indexed = connection.execute(
            "SELECT f.shift_id,f.t,f.zone,f.radius "
            "FROM feed f JOIN shifts s USING(shift_id) "
            "WHERE s.shift_end<=? AND f.t>=s.shift_start AND f.t<s.shift_end "
            "ORDER BY f.shift_id,f.t,f.rowid", (TRAIN,)
        )
        for _, records in groupby(indexed, lambda row: row[0]):
            previous = None
            for _, time, zone, radius in records:
                if radius <= 0 or not zone.isdecimal():
                    continue
                if previous and time - previous[0] < 15:
                    continue
                if previous and time - previous[0] <= 60:
                    for context in radius_context(zone, time, previous[1]):
                        histograms[context][radius] += 1
                previous = time, radius
    dump(WORK / "search_radius.json", histograms)


if __name__ == "__main__":
    main()
