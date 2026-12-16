#!/usr/bin/env bash
set -euo pipefail
mkdir -p evidence/final
out=evidence/final/b9-load-levels.txt
: > "$out"
for level in "low 50 5" "medium 200 20" "high 500 50"; do
  set -- $level
  echo "=== level=$1 requests=$2 concurrency=$3 $(date '+%H:%M:%S') ===" | tee -a "$out"
  docker compose exec -T -e LEVEL="$1" -e REQUEST_COUNT="$2" -e CONCURRENCY="$3" \
    api python scripts/load_transfers.py | tee -a "$out"
  sleep 5
done
echo "=== reconcile after load ===" | tee -a "$out"
curl -s http://localhost:8000/reconcile | python3 -m json.tool | tee -a "$out"
