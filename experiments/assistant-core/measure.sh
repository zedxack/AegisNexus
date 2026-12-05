#!/usr/bin/env bash
# Stage 11a-2 measurement: 5 real questions through the CLI (inside the backend container, i.e. the
# production path: backend -> internal network -> assistant-llm), one after another, on AC power.
# Needs `make up` + `make assistant-up` (warm-up done). ASSISTANT_ENABLED is switched on for these
# CLI calls only (`exec -e`), the stack's configuration is not changed.
# Output: experiments/assistant-core/results/<UTC timestamp>.jsonl (one JSON object per question).
set -euo pipefail
cd "$(dirname "$0")/../.."

on_ac=0
for f in /sys/class/power_supply/*/online; do
  [ -r "$f" ] && [ "$(cat "$f")" = "1" ] && on_ac=1
done
if [ "$on_ac" != 1 ]; then
  echo "not on AC power: measurement refused" >&2
  exit 1
fi

QUESTIONS=(
  "web-01 serverining hozirgi holati qanday?"
  "Oxirgi 24 soatda qaysi alertlar bo'ldi?"
  "Oxirgi 1 soatda db-01 da xotira (mem.percent) qanday bo'ldi?"
  "Eng so'nggi insident nima sababdan bo'ldi?"
  "Eng so'nggi insidentga o'xshash avvalgi insidentlar bormi?"
)

out_dir=experiments/assistant-core/results
mkdir -p "$out_dir"
out="$out_dir/$(date -u +%Y%m%dT%H%M%SZ).jsonl"
compose=(docker compose --env-file .env -f deploy/docker-compose.yml)

for q in "${QUESTIONS[@]}"; do
  echo "=== $q" >&2
  load=$(cut -d' ' -f1 /proc/loadavg)
  json=$("${compose[@]}" exec -T -e ASSISTANT_ENABLED=true backend \
    python -m app.cli assistant ask "$q" --json | tail -1)
  python3 -c 'import json,sys; d=json.loads(sys.argv[1]); d["question"]=sys.argv[2]; d["loadavg1_before"]=float(sys.argv[3]); print(json.dumps(d, ensure_ascii=False))' \
    "$json" "$q" "$load" >> "$out"
  sleep 20  # let the CPU settle between questions
done
echo "$out"
