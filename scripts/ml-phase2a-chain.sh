#!/usr/bin/env bash
# Stage 9 phase 2a, unattended and offline-capable (images are already built):
#   wait for the ML soak -> compose up -d (new images) -> verify ML import in the analyzer container
#   -> train (Stage 8 soak + ML soak, minus the image-build window) -> tuning-ml REPEAT=3 (detection)
#   -> offline grid -> rule -> write deploy/rules/ml.yml (NO commit; freeze commit is manual).
# Usage: systemd-inhibit --what=sleep:idle:handle-lid-switch scripts/ml-phase2a-chain.sh \
#          <soak-pid> <ml-soak-run-id> <stage8-soak-run-id> <build-start-utc> <build-end-utc>
# Any failing step stops the chain (set -euo pipefail) and the reason is the last log line.
set -euo pipefail
PID=${1:?soak pid}
S9=${2:?ml soak run id}
S8=${3:?stage 8 soak run id}
EX="${4:?build start}/${5:?build end}"
cd "$(dirname "$0")/.."
B="uv run --directory backend"
COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml"
say() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) CHAIN: $*"; }

say "waiting for soak process $PID"
while kill -0 "$PID" 2>/dev/null; do sleep 30; done
STATUS=$($B python -m app.experiments list | awk -v id="$S9" '$1==id {print $4}')
say "soak run $S9 status=$STATUS"
[ "$STATUS" = "completed" ] || { say "FAILED: soak is not completed"; exit 1; }

say "compose up -d (no build)"
$COMPOSE up -d --no-build
sleep 20
$COMPOSE ps --format '{{.Service}} {{.State}} {{.Health}}'
$COMPOSE exec -T analyzer python -c "import sklearn, numpy, joblib; print('ML import ok in container: sklearn', sklearn.__version__, 'numpy', numpy.__version__)"
$COMPOSE exec -T analyzer python -c "import app.analyzer.ml.runner, app.analyzer.ml.model; print('app.analyzer.ml imports ok')"

say "train (excluding build window $EX)"
$B python -m app.analyzer.ml train --run "$S8" --run "$S9" --exclude "$EX"
$B python -m app.analyzer.ml status

say "tuning-ml run REPEAT=3 detection"
$B python -m app.experiments run --plan tuning-ml --repeat 3 --mode detection
RUN=$($B python -m app.experiments list | awk '$2=="tuning-ml" && $4=="completed" {print $1; exit}')
[ -n "$RUN" ] || { say "FAILED: no completed tuning-ml run"; exit 1; }
say "tuning-ml run $RUN"

say "offline grid"
$B python -m app.experiments ml-tune "$RUN"
python3 scripts/ml-freeze.py "experiments/results/tuning-ml-${RUN:0:8}/selection.json"
git diff --stat deploy/rules/ml.yml
say "DONE: review deploy/rules/ml.yml, then commit 'chore: freeze ML params' (not committed)"
