#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
export V2_WORK="${V2_WORK:-/tmp/drivee-v2}"
export DRIVEE_WORK="$V2_WORK"
export PYTHONDONTWRITEBYTECODE=1
S=research/simulator_v2/scripts
export PYTHONPATH="$PWD/$S"
mkdir -p "$V2_WORK"
python3 research/driver_efficiency/scripts/ingest.py
for stage in extract prepare fit fit_exposure fit_feed_size fit_notice_state fit_feed_refresh calibrate replay exposure_check report diagnosis; do
  python3 "$S/$stage.py"
done
python3 -m unittest discover -s research/simulator_v2/tests -v
python3 "$S/verify.py"
