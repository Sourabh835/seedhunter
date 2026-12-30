#!/usr/bin/env bash
# seedhunter — one-command remote run (Google Colab / Kaggle / any Linux box).
#
#   GH_TOKEN=ghp_xxx TG_TOKEN=123:abc TG_CHAT=5479961485 \
#     bash scripts/remote_run.sh 8 2
#
#   arg 1 = hours to run (default 6)
#   arg 2 = worker processes (default 2, Colab free = 2 cores)
#
# Everything is idempotent: deps, bloom filter, telegram config and the sqlite
# DB are only created when missing, so you can re-run the same cell every day.
set -u
cd "$(dirname "$0")/.." || exit 1

HOURS="${1:-6}"
WORKERS="${2:-2}"
DB="${SEEDHUNTER_DB:-runtime/remote.db}"
TOPUP="${TOPUP:-2000000}"
SCOPE="${SCOPE:-deep}"
GEN="${GEN:-1}"
SECONDS_RUN=$(awk "BEGIN{printf \"%d\", $HOURS*3600}")

mkdir -p data/filters data/corpus runtime
export PYTHONPATH=src
export SEEDHUNTER_DB="$DB"

echo "== seedhunter remote run =="
echo "   db=$DB hours=$HOURS workers=$WORKERS scope=$SCOPE topup=$TOPUP"

# 1. dependencies -------------------------------------------------------------
python - <<'EOF' || pip -q install coincurve pycryptodome
import coincurve, Crypto
EOF
python -c "import seedhunter, sys; print('   seedhunter ok', sys.version.split()[0])"

# 2. bloom filter (223 MB release asset, skipped when already present) --------
if [ ! -s data/filters/btc_funded.npy ] || [ "$(wc -c < data/filters/btc_funded.npy)" -lt 100000000 ]; then
  echo "   downloading bloom filter (223 MB) ..."
  # Private repo: the API asset endpoint needs Accept: application/octet-stream,
  # otherwise GitHub returns a 1 KB JSON metadata blob instead of the binary.
  curl -sL --retry 5 --retry-all-errors --retry-delay 3 \
    -H "Authorization: token ${GH_TOKEN:-}" -H "Accept: application/octet-stream" \
    -o data/filters/btc_funded.npy \
    "https://api.github.com/repos/Sourabh835/seedhunter/releases/assets/809235380"
  SZ=$(wc -c < data/filters/btc_funded.npy 2>/dev/null || echo 0)
  if [ "$SZ" -lt 100000000 ]; then
    echo "   !! filter download failed (${SZ} bytes). GH_TOKEN missing/wrong?"
    head -c 200 data/filters/btc_funded.npy 2>/dev/null; echo
    exit 1
  fi
  echo "   filter ok: $(( SZ / 1048576 )) MB"
else
  echo "   filter present: $(du -h data/filters/btc_funded.npy | cut -f1)"
fi
# integrity: a truncated filter silently misses every address (no error at all)
EXPECT=$(awk '{print $1}' scripts/filters.sha256 2>/dev/null)
if [ -n "$EXPECT" ]; then
  GOT=$(sha256sum data/filters/btc_funded.npy | awk '{print $1}')
  if [ "$GOT" != "$EXPECT" ]; then
    echo "   !! filter sha256 mismatch"
    echo "      expected $EXPECT"
    echo "      got      $GOT"
    echo "      deleting corrupt filter and aborting"
    rm -f data/filters/btc_funded.npy
    exit 1
  fi
  echo "   filter sha256 ok"
fi
# count metadata; Bloom.load reads n_bits/k from this sidecar
if [ ! -s data/filters/btc_funded.npy.json ]; then
  curl -sL --retry 5 --retry-all-errors -H "Authorization: token ${GH_TOKEN:-}" \
    -H "Accept: application/octet-stream" -o data/filters/btc_funded.npy.json \
    "https://api.github.com/repos/Sourabh835/seedhunter/releases/assets/809236480" 2>/dev/null
fi
if ! grep -q n_bits data/filters/btc_funded.npy.json 2>/dev/null; then
  printf '%s\n' '{"n_bits": 1782820859, "k": 20, "count": 24243351, "chain": "btc"}' \
    > data/filters/btc_funded.npy.json
fi
echo "   filter_id=$EXPECT utxo_height=0"

# 3. corpora (skip the 133 MB leak list on short runs; markov works without it) -
if [ ! -f data/corpus/scripture_bible.txt ]; then
  echo "   fetching corpora ..."
  bash scripts/fetch_corpus.sh >/dev/null 2>&1 || echo "   (corpus fetch had warnings, continuing)"
fi

# 4. telegram alerts ----------------------------------------------------------
if [ -n "${TG_TOKEN:-}" ]; then
  python - <<EOF
from seedhunter import notify
notify.save_cfg({"telegram_bot_token": "${TG_TOKEN}", "telegram_chat_id": "${TG_CHAT:-}"})
print("   telegram configured:", notify.channels())
EOF
fi

# 5. db + search --------------------------------------------------------------
python -u -m seedhunter.cli init >/dev/null
if [ "$GEN" = "1" ]; then
  python -u -m seedhunter.cli gen --all-text --limit 60000 2>&1 | tail -3
  if [ -f data/corpus/rockyou.txt ]; then
    python -u -m seedhunter.cli gen --breach data/corpus/rockyou.txt --limit 400000 2>&1 | tail -2
  fi
fi
python -u -m seedhunter.cli run --workers "$WORKERS" --seconds "$SECONDS_RUN" \
  --scope "$SCOPE" --topup "$TOPUP"

echo "== done =="
python -u -m seedhunter.cli stats | head -12
