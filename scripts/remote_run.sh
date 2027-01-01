#!/usr/bin/env bash
# seedhunter — one-command remote run (Google Colab / Kaggle / any Linux box).
#
#   TG_TOKEN=123:abc TG_CHAT=5479961485 bash scripts/remote_run.sh 8 2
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
SCOPE="${SCOPE:-all}"
GEN="${GEN:-1}"
SECONDS_RUN=$(awk "BEGIN{printf \"%d\", $HOURS*3600}")

mkdir -p data/filters data/corpus runtime
export PYTHONPATH=src
export SEEDHUNTER_DB="$DB"

echo "== seedhunter remote run =="
echo "   db=$DB hours=$HOURS workers=$WORKERS scope=$SCOPE topup=$TOPUP"

# 1. dependencies -------------------------------------------------------------
python - <<'PY' || python -m pip -q install -e .
import coincurve, Crypto, numpy
PY
python -c "import seedhunter, sys; print('   seedhunter ok', sys.version.split()[0])"

# 2. bloom filters (release assets; only families present in SCOPE are fetched) -
BASE_URL="${FILTER_BASE:-https://github.com/saadahmed63847-gif/seedhunter/releases/download/filters-v2}"
python -u scripts/get_filters.py --scope "$SCOPE" --base "$BASE_URL" || {
  echo "   !! no filter could be loaded - aborting"
  exit 1
}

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
  python -u -m seedhunter.cli gen --weak 2>&1 | tail -2
  python -u -m seedhunter.cli gen --all-text --limit 60000 2>&1 | tail -3
  if [ -f data/corpus/lyrics_en.txt ]; then
    python -u -m seedhunter.cli gen --all-text --text data/corpus/lyrics_en.txt --limit 80000 2>&1 | tail -2
  fi
  python -u -m seedhunter.cli gen --remix 60000 2>&1 | tail -2
  if [ -f data/corpus/rockyou.txt ]; then
    python -u -m seedhunter.cli gen --breach data/corpus/rockyou.txt --limit 400000 2>&1 | tail -2
  fi
fi
python -u -m seedhunter.cli run --workers "$WORKERS" --seconds "$SECONDS_RUN" \
  --scope "$SCOPE" --topup "$TOPUP" --shuffle

# 6. check the bloom hits against real explorers (one API call each, no login) ---
python -u -m seedhunter.cli verify --limit 500 2>&1 || true

echo "== done =="
python -u -m seedhunter.cli stats >/dev/null 2>&1 || true
