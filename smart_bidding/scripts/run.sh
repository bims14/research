#!/usr/bin/env bash
set -euo pipefail

study="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
root="$(cd -- "$study/../.." && pwd)"
export DRIVEE_DATA="${DRIVEE_DATA:-$root/drivee_case_data/data}"
export DRIVEE_WORK="${DRIVEE_WORK:-$study/.work}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$DRIVEE_WORK" "$study/models" "$study/figures"
if [[ "$DRIVEE_WORK" != /* ]]; then
  DRIVEE_WORK="$(cd -- "$DRIVEE_WORK" && pwd)"
fi

if [[ ! -f "$DRIVEE_WORK/ingest.complete" ]]; then
  python3 "$root/research/driver_efficiency/scripts/ingest.py"
  touch "$DRIVEE_WORK/ingest.complete"
fi
if [[ ! -s "$DRIVEE_WORK/feed_features.csv" ]]; then
  g++ -std=c++20 -O3 "$study/scripts/feed.cpp" -o "$DRIVEE_WORK/feed"
  "$DRIVEE_WORK/feed" "$DRIVEE_DATA/bids.csv" "$DRIVEE_DATA/orders.csv" \
    < "$DRIVEE_DATA/feed_snapshots.csv" > "$DRIVEE_WORK/feed_features.partial"
  mv -- "$DRIVEE_WORK/feed_features.partial" "$DRIVEE_WORK/feed_features.csv"
fi
python3 "$study/scripts/prepare.py"
g++ -std=c++20 -O3 "$study/scripts/fit.cpp" -o "$DRIVEE_WORK/fit"
"$DRIVEE_WORK/fit" "$DRIVEE_WORK" "$study"
python3 "$study/scripts/evaluate.py"
python3 "$study/scripts/factual.py"
python3 "$study/scripts/behavior.py"
python3 "$study/scripts/figures.py"
python3 -m unittest discover -s "$study/tests" -v
