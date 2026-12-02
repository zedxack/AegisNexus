#!/usr/bin/env bash
# Stage 9 phase 2a chain (run AFTER the 6 h ML soak finished and the images were rebuilt):
#   train (Stage 8 soak + ML soak) -> tuning-ml run (REPEAT=3, detection) -> offline grid -> freeze.
# Usage: scripts/ml-phase2a.sh <stage8-soak-run-id> <ml-soak-run-id>
# Run under: systemd-inhibit --what=sleep:idle:handle-lid-switch scripts/ml-phase2a.sh ... (log in experiments/logs/)
# Never touches baseline.yml / holdout.yml data (the tools refuse). It does NOT commit: freeze commit is manual.
set -euo pipefail
S8=${1:?stage 8 soak run id}
S9=${2:?ml soak run id}
cd "$(dirname "$0")/.."
B="uv run --directory backend"

$B python -m app.analyzer.ml train --run "$S8" --run "$S9"
$B python -m app.experiments run --plan tuning-ml --repeat 3 --mode detection
RUN=$($B python -m app.experiments list | awk '$2=="tuning-ml" && $4=="completed" {print $1; exit}')
test -n "$RUN" || { echo "no completed tuning-ml run found" >&2; exit 1; }
$B python -m app.experiments ml-tune "$RUN"
python3 scripts/ml-freeze.py "experiments/results/tuning-ml-${RUN:0:8}/selection.json"
echo "done: review the diff of deploy/rules/ml.yml, then commit 'chore: freeze ML params'"
