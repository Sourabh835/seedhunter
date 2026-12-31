#!/usr/bin/env bash
# run24.sh — run seedhunter continuously (24h blocks, restarts forever) until killed.
#   bash scripts/run24.sh [workers]
#   stop: pkill -f run24.sh ; pkill -f "seedhunter.cli run"
set -u
cd "$(dirname "$0")/.." || exit 1
W="${1:-$(nproc 2>/dev/null || echo 2)}"
HOURS="${HOURS:-24}"
TOPUP="${TOPUP:-500000}"; export TOPUP
SCOPE="${SCOPE:-all}"; export SCOPE
mkdir -p runtime
echo "[run24] starting: workers=$W hours_per_block=$HOURS db=${SEEDHUNTER_DB:-runtime/remote.db}"
while true; do
  bash scripts/remote_run.sh "$HOURS" "$W"
  echo "[run24] block ended $(date -u +%FT%TZ), restarting in 5s"
  sleep 5
done
