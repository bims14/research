#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
S=research/optimal_order_selection/scripts
export OPTIMAL_WORK="${OPTIMAL_WORK:-/tmp/drivee-optimal}"
export OPTIMAL_OUT="$PWD/research/optimal_order_selection"
export DRIVEE_WORK="${DRIVEE_WORK:-/tmp/drivee-research}"
export DRIVEE_DATA="${DRIVEE_DATA:-$PWD/drivee_case_data/data}"
export PYTHONDONTWRITEBYTECODE=1
PY="${PYTHON_BIN:-python3}"
NODE="${NODE_BIN:-node}"
CXX="${CXX:-g++}"
mkdir -p "$OPTIMAL_WORK" "$OPTIMAL_OUT/figures"
test -s "$DRIVEE_WORK/analysis.sqlite" && test -s "$DRIVEE_WORK/models.json" || {
    printf '%s\n' 'Missing prior derived tables. See optimal_order_selection/README.md.' >&2
    exit 1
}
echo '1. Sample and stream first observed order exposures'
"$CXX" -O3 -std=c++20 "$S/exposures.cpp" -o "$OPTIMAL_WORK/exposures"
if [[ -n "${DRIVEE_FEED_ZIP:-}" ]]; then
    "$PY" -c 'import shutil,sys; from zipfile import ZipFile; z=ZipFile(sys.argv[1]); shutil.copyfileobj(z.open("data/feed_snapshots.csv"),sys.stdout.buffer,1<<20)' "$DRIVEE_FEED_ZIP" |
        "$OPTIMAL_WORK/exposures" "$DRIVEE_DATA" "$OPTIMAL_WORK"
else
    "$OPTIMAL_WORK/exposures" "$DRIVEE_DATA" "$OPTIMAL_WORK" < "$DRIVEE_DATA/feed_snapshots.csv"
fi
echo '2. Fit point processes, waiting, bids, and build replay cohort'
"$PY" "$S/process.py"
"$PY" "$S/diagnostics.py"
"$PY" "$S/competing_wait.py"
"$PY" "$S/bids.py"
"$PY" "$S/scenarios.py"
echo '3. Lock environment and strategies on validation only'
"$NODE" "$S/replay.mjs" calibrate
"$NODE" "$S/replay.mjs" policy_validation
"$PY" "$S/evaluate.py" select
echo '4. Paired holdout experiment, factorial ablation and inference'
"$NODE" "$S/replay.mjs" ablation
"$NODE" "$S/replay.mjs" test
"$PY" "$S/evaluate.py" evaluate
"$PY" "$S/publish.py"
"$PY" "$S/verify.py"
