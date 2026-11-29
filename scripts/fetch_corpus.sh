#!/usr/bin/env bash
# Fetch the big corpora. Every source is optional: a failure just prints and moves on.
# Output: data/corpus/*.txt (the generators read data/corpus by glob).
set -u
cd "$(dirname "$0")/.." || exit 1
mkdir -p data/corpus
UA="Mozilla/5.0"

get () {  # get <url> <outfile> [min_bytes]
  local url="$1" out="$2" min="${3:-1000}"
  if [ -s "$out" ] && [ "$(wc -c <"$out")" -ge "$min" ]; then
    echo "  have  $(basename "$out")  $(wc -c <"$out") bytes"; return 0
  fi
  echo "  fetch $(basename "$out") ..."
  if curl -sL --max-time 1800 -A "$UA" "$url" -o "$out"; then
    local sz; sz=$(wc -c <"$out" 2>/dev/null || echo 0)
    if [ "$sz" -ge "$min" ]; then echo "  ok    $(basename "$out")  $sz bytes"
    else echo "  SMALL $(basename "$out") $sz bytes"; rm -f "$out"; fi
  else
    echo "  FAIL  $url"; rm -f "$out"
  fi
}

echo "[1] quotes"
get "https://raw.githubusercontent.com/JamesFT/Database-Quotes-JSON/master/quotes.json" \
    data/corpus/raw_quotes.json 100000

echo "[2] scripture (Gutenberg: Bible / Gita / Quran)"
get "https://www.gutenberg.org/cache/epub/10/pg10.txt"    data/corpus/raw_bible.txt  1000000
get "https://www.gutenberg.org/cache/epub/2388/pg2388.txt" data/corpus/raw_gita.txt   100000
get "https://www.gutenberg.org/cache/epub/2800/pg2800.txt" data/corpus/raw_quran.txt  100000

echo "[3] leaked passwords (RockYou)"
get "https://raw.githubusercontent.com/brannondorsey/naive-hashcat/master/rockyou.txt" \
    data/corpus/rockyou.txt 50000000

echo "[4] English word corpus for the markov prior (Gutenberg: Moby Dick + Sherlock)"
get "https://www.gutenberg.org/cache/epub/2701/pg2701.txt" data/corpus/raw_novel1.txt 500000
get "https://www.gutenberg.org/cache/epub/1661/pg1661.txt" data/corpus/raw_novel2.txt 300000

echo "[5] normalize raw -> generator-ready text"
export PYTHONPATH=src
python - <<'PY'
import json, os, re, glob
C = "data/corpus"

def w(name, lines):
    with open(os.path.join(C, name), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    print(f"  wrote {name}: {len(lines):,} lines")

# quotes.json -> one quote per line
p = os.path.join(C, "raw_quotes.json")
if os.path.exists(p):
    try:
        data = json.load(open(p, encoding="utf-8", errors="ignore"))
        qs = [d.get("quote", "").replace("\n", " ") for d in data if d.get("quote")]
        w("quotes_big.txt", qs)
    except Exception as e:
        print("  quotes parse failed:", e)

# gutenberg plaintext -> sentence-per-line
def sentences(src, dst, limit=400_000):
    if not os.path.exists(os.path.join(C, src)):
        return
    txt = open(os.path.join(C, src), encoding="utf-8", errors="ignore").read()
    txt = re.sub(r"\s+", " ", txt)
    parts = re.split(r"(?<=[.!?])\s+", txt)
    parts = [s.strip() for s in parts if 40 <= len(s) <= 300]
    w(dst, parts[:limit])

sentences("raw_bible.txt", "scripture_bible.txt")
sentences("raw_gita.txt", "scripture_gita.txt")
sentences("raw_quran.txt", "scripture_quran.txt")
sentences("raw_novel1.txt", "text_novel1.txt")
sentences("raw_novel2.txt", "text_novel2.txt")
PY

echo "[6] sizes"
ls -la data/corpus/*.txt | awk '{printf "  %-28s %8.1f MB\n", $9, $5/1048576}'
du -sh data/corpus
