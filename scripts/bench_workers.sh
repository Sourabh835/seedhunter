#!/usr/bin/env bash
# Worker-scaling benchmark: same 40s slice, 1..4 workers.
cd "$(dirname "$0")/.." || exit 1
export PYTHONPATH=src
for W in 1 2 3 4; do
  rm -f "runtime/b$W.db" "runtime/b$W.db-wal" "runtime/b$W.db-shm"
  SEEDHUNTER_DB="runtime/b$W.db" python -u -m seedhunter.cli run \
    --workers "$W" --seconds 40 --scope deep --topup 60000 > "runtime/b$W.log" 2>&1
  LINE=$(grep "phrase/s" "runtime/b$W.log" | tail -1)
  echo "workers=$W  ->  $LINE"
done
rm -f runtime/b1.db* runtime/b2.db* runtime/b3.db* runtime/b4.db*
