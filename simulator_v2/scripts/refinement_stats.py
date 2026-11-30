"""Compare refinement runs with their exactly matched published replay rows."""
import argparse
from collections import defaultdict
import random
from pathlib import Path
from statistics import mean

from common import OUT, rows, write


def average(records, metric):
    if metric == "gap":
        count = sum(int(r["gap_n"]) for r in records)
        return (sum(float(r["gap"]) * int(r["gap_n"]) for r in records if int(r["gap_n"]))
                / count) if count else None
    if metric == "zero":
        return mean(float(r["gross"]) == 0 for r in records)
    return mean(float(r[metric]) for r in records)


def gross_intervals(history, baseline, variant):
    groups = defaultdict(lambda: [0., 0., 0., 0])
    for h, b, v in zip(history, baseline, variant):
        record = groups[h["driver"]]
        gross = float(v["gross"])
        record[0] += gross
        record[1] += float(h["gross"])
        record[2] += float(b["gross"])
        record[3] += 1
    vectors = tuple(groups.values())
    rng = random.Random(20251130)
    differences, gains = [], []
    for _ in range(2000):
        sample = rng.choices(vectors, k=len(vectors))
        simulated, observed, old, count = map(sum, zip(*sample))
        if observed:
            differences.append(simulated / observed - 1)
        gains.append((simulated - old) / count)
    sorted_differences = sorted(differences)
    sorted_gains = sorted(gains)
    return tuple(values[int((len(values) - 1) * q)] if values else ""
                 for values in (sorted_differences, sorted_gains) for q in (0.025, 0.975))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    published = {(r["shift"], r["seed"], r["side"]): r for r in rows(OUT / "paired_replay.csv")}
    results = []
    for path in args.paired:
        groups = defaultdict(list)
        for row in rows(path):
            if row["variant"] != "history":
                groups[row["variant"]].append(row)
        for name, records in groups.items():
            keys = [(r["shift"], r["seed"]) for r in records]
            assert len(keys) == len(set(keys)), (path, name)
            historical = [published[*key, "historical"] for key in keys]
            baseline = [published[*key, "simulated"] for key in keys]
            lo, hi, gain_lo, gain_hi = gross_intervals(historical, baseline, records)
            for metric in ("gross", "bids", "rides", "pickup", "drive", "notices", "feed_size",
                           "feed_bids", "notice_bids", "gap", "zero"):
                h, b, v = (average(values, metric) for values in (historical, baseline, records))
                results.append(dict(
                    input=path.name, variant=name, split=historical[0]["split"], metric=metric,
                    shifts=len({s for s, _ in keys}), seeds=len({seed for _, seed in keys}),
                    historical=h, baseline=b, simulated=v, relative=v/h-1 if h and v is not None else "",
                    baseline_relative=b/h-1 if h and b is not None else "",
                    gain_vs_baseline=v-b if v is not None and b is not None else "",
                    gross_low95=lo if metric == "gross" else "", gross_high95=hi if metric == "gross" else "",
                    gain_low95=gain_lo if metric == "gross" else "", gain_high95=gain_hi if metric == "gross" else "",
                ))
    write(args.output, results)


if __name__ == "__main__":
    main()
