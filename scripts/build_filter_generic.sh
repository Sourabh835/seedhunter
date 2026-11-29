#!/usr/bin/env bash
# Build a bloom filter from ANY list of addresses.
#   usage: bash scripts/build_filter_generic.sh ADDRESS_FILE CHAIN OUT_NAME [CAPACITY]
#   e.g.  bash scripts/build_filter_generic.sh eth_addrs.txt eth eth_funded 200000000
# Accepts one address per line, or CSV/TSV where the address is the 1st column.
set -o pipefail
cd "$(dirname "$0")/.." || exit 1
export PYTHONPATH=src

FILE="${1:?address file required}"
CHAIN="${2:-btc}"
NAME="${3:-$CHAIN}"
CAP="${4:-60000000}"

[[ -f "$FILE" ]] || { echo "no such file: $FILE"; exit 1; }

awk -F'[,\t]' 'NF>0 && $1!="" && $1!~/^address$/ {print $1}' "$FILE" \
  | python -m seedhunter.bloom --build "data/filters/${NAME}.npy" \
      --capacity "$CAP" --fpr 1e-6 \
      --meta "{\"chain\":\"${CHAIN}\",\"source\":\"file:${FILE}\",\"unit\":\"address\"}"
