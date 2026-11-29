#!/usr/bin/env bash
# Build the FULL funded-BTC bloom filter, resumable.
#
# The first attempt died mid-stream ("gzip: stdin: unexpected end of file") and
# produced a partial 24.2M filter. This version downloads to disk first with
# byte-range resume, verifies the length, then parses. Safe to re-run.
set -u
cd "$(dirname "$0")/.." || exit 1
export PYTHONPATH=src

URL="https://gz.blockchair.com/bitcoin/addresses/blockchair_bitcoin_addresses_latest.tsv.gz"
EXPECT=1784534915
GZ=data/tmp/btc_addr.tsv.gz
OUT=data/filters/btc_funded_full.npy
mkdir -p data/tmp data/filters

echo "[$(date -u +%H:%M:%S)] downloading (resumable) -> $GZ"
for attempt in $(seq 1 40); do
  have=$(stat -c %s "$GZ" 2>/dev/null || echo 0)
  if [ "$have" -ge "$EXPECT" ]; then
    echo "[$(date -u +%H:%M:%S)] complete: $have bytes"
    break
  fi
  echo "  attempt $attempt: have $have / $EXPECT"
  curl -sL -C - --retry 8 --retry-delay 5 --retry-all-errors \
       --max-time 3000 -A "Mozilla/5.0" "$URL" -o "$GZ" || true
  sleep 5
done

have=$(stat -c %s "$GZ" 2>/dev/null || echo 0)
if [ "$have" -lt "$EXPECT" ]; then
  echo "  WARNING: only $have bytes, building from partial file anyway"
fi

echo "[$(date -u +%H:%M:%S)] building bloom (capacity 62M, fpr 1e-6)"
gunzip -c "$GZ" \
  | awk -F'\t' 'NR>1 && $1!="" {print $1}' \
  | python -m seedhunter.bloom --build "$OUT" \
      --capacity 62000000 --fpr 1e-6 \
      --meta '{"chain":"btc","source":"blockchair/addresses/latest (full)","unit":"address"}'

rm -f "$GZ"
echo "[$(date -u +%H:%M:%S)] done -> $OUT"
python -c "
from seedhunter import notify
import json
m=json.load(open('$OUT.json'))
notify.send(f\"BTC filter rebuilt: {m['count']:,} addresses, {m['bytes']/1e6:.0f} MB\")
print(m)
" 2>/dev/null || true
