#!/usr/bin/env bash
# Build the funded-BTC-address bloom filter.
# Source: Blockchair daily "addresses" snapshot (only funded addresses, addr<TAB>balance).
# Streaming: nothing large touches disk except the ~206 MB filter.
set -o pipefail
cd "$(dirname "$0")/.." || exit 1
export PYTHONPATH=src
URL="https://gz.blockchair.com/bitcoin/addresses/blockchair_bitcoin_addresses_latest.tsv.gz"
mkdir -p data/filters
echo "[$(date -u +%H:%M:%S)] downloading + building filter from $URL"
curl -s --max-time 7200 "$URL" \
  | gunzip -c \
  | awk -F'\t' 'NR>1 && $1!="" {print $1}' \
  | python -m seedhunter.bloom --build data/filters/btc_funded.npy \
      --capacity 62000000 --fpr 1e-6 \
      --meta '{"chain":"btc","source":"blockchair/addresses/latest","unit":"address"}'
echo "[$(date -u +%H:%M:%S)] done"
