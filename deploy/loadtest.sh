#!/usr/bin/env bash
# T15: run the GET /queue load test at 10/25/50 users x 60 s and keep the CSVs.
# Usage (stack must be up):  bash deploy/loadtest.sh [host] [duration]
set -euo pipefail
HOST="${1:-http://localhost:8000}"
DUR="${2:-60s}"
OUT="docs/loadtest"
mkdir -p "$OUT"
curl -sf "$HOST/health" >/dev/null || { echo "API not healthy at $HOST"; exit 1; }
for U in 10 25 50; do
  echo "== $U users, $DUR"
  locust -f deploy/locustfile.py --headless -u "$U" -r "$U" -t "$DUR" --host "$HOST" \
         --csv "$OUT/u$U" --only-summary --loglevel WARNING
done
curl -s "$HOST/metrics" | grep -E '^nrw_(http_request_duration_seconds_(count|sum)|http_requests_total)\{method="GET",route="/queue"' > "$OUT/server_metrics_after.txt" || true
echo "CSV results in $OUT/"
