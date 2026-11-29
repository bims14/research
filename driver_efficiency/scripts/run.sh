#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
S=research/driver_efficiency/scripts
export DRIVEE_DATA="${DRIVEE_DATA:-$PWD/drivee_case_data/data}"
export DRIVEE_WORK="${DRIVEE_WORK:-/tmp/drivee-research}"
export PYTHONDONTWRITEBYTECODE=1
PY="${PYTHON_BIN:-python3}"
CXX="${CXX:-g++}"
NODE="${NODE_BIN:-node}"
mkdir -p "$DRIVEE_WORK" research/driver_efficiency/figures

echo '1. Read-only imports, joins and quality audit'
"$PY" "$S/ingest.py"
"$PY" "$S/history.py"
"$CXX" -std=c++20 -O3 "$S/feed.cpp" -o "$DRIVEE_WORK/feed"
"$CXX" -std=c++20 -O3 "$S/feed_index.cpp" -o "$DRIVEE_WORK/feed_index"
if [[ -n "${DRIVEE_FEED_ZIP:-}" ]]; then
    "$PY" -c 'from zipfile import ZipFile; import shutil,sys; z=ZipFile(sys.argv[1]); shutil.copyfileobj(z.open("data/feed_snapshots.csv"),sys.stdout.buffer,1<<20)' "$DRIVEE_FEED_ZIP" |
        "$DRIVEE_WORK/feed" "$DRIVEE_DATA" "$DRIVEE_WORK"
else
    "$DRIVEE_WORK/feed" "$DRIVEE_DATA" "$DRIVEE_WORK" < "$DRIVEE_DATA/feed_snapshots.csv"
fi
"$DRIVEE_WORK/feed_index" "$DRIVEE_DATA/feed_snapshots.csv" > "$DRIVEE_WORK/feed_index.csv"

echo '2. Aggregates, chronological models and historical choice analysis'
"$PY" "$S/aggregates.py"
"$PY" "$S/partitions.py"
"$PY" "$S/models.py"
"$PY" "$S/descriptive.py"
"$PY" "$S/choices.py"
"$PY" "$S/extended.py"
"$PY" "$S/driver_screen.py"
"$PY" "$S/notice_dynamic.py"

echo '3. Existing Drivee Lab engine, validation and policy sensitivity'
"$PY" "$S/prepare_sim.py"
"$NODE" "$S/simulate.mjs"
DRIVEE_SIM_MODE=extended "$NODE" "$S/simulate.mjs"
"$PY" "$S/sim_results.py"
"$PY" "$S/audit_detail.py"

echo '4. Results, artifact validation and figures'
"$PY" "$S/verify_artifacts.py"
"$PY" "$S/publish.py"
"$PY" "$S/figures.py"
