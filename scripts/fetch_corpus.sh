#!/usr/bin/env bash
# Fetch real corpora. Verified URLs (Blockchair/Gutenberg are rate limited from
# some IPs, GitHub raw works). Each source is optional.
set -u
cd "$(dirname "$0")/.." || exit 1
mkdir -p data/corpus
UA="Mozilla/5.0"
FAIL=0

get () {  # get <url> <out> [min_bytes]
  local url="$1" out="$2" min="${3:-1000}" sz
  if [ -s "$out" ] && [ "$(wc -c <"$out")" -ge "$min" ]; then
    echo "  have   $(basename "$out")  $(( $(wc -c <"$out") / 1024 )) KB"; return 0
  fi
  printf "  fetch  %-16s ... " "$(basename "$out")"
  if curl -sL --max-time 2400 -A "$UA" "$url" -o "$out.part"; then
    sz=$(wc -c <"$out.part" 2>/dev/null || echo 0)
    if [ "$sz" -ge "$min" ]; then mv "$out.part" "$out"; echo "$(( sz / 1024 )) KB"
    else rm -f "$out.part"; echo "SMALL($sz) -- skipped"; FAIL=$((FAIL+1)); fi
  else
    rm -f "$out.part"; echo "FAIL -- skipped"; FAIL=$((FAIL+1))
  fi
}

echo "[1] leaked passwords (RockYou, 14.3M)"
get "https://github.com/brannondorsey/naive-hashcat/releases/download/data/rockyou.txt" \
    data/corpus/rockyou.txt 100000000

echo "[2] English word list (markov prior + repair dictionary)"
get "https://raw.githubusercontent.com/dwyl/english-words/master/words_alpha.txt" \
    data/corpus/words_alpha.txt 1000000

echo "[3] quotes (7 MB json)"
get "https://raw.githubusercontent.com/JamesFT/Database-Quotes-JSON/master/quotes.json" \
    data/corpus/raw_quotes.json 100000

echo "[4] scripture: King James Bible"
get "https://raw.githubusercontent.com/thiagobodruk/bible/master/json/en_kjv.json" \
    data/corpus/raw_bible.json 1000000

echo "[5] scripture: Bhagavad Gita (verse data)"
get "https://raw.githubusercontent.com/gita/gita/main/data/verse.json" \
    data/corpus/raw_gita.json 100000

echo "[6] song lyrics (Hindi Bollywood / English 57k songs)"
get "https://raw.githubusercontent.com/hbdeshmukh/bollywood-lyrics/main/lyrics.csv" \
    data/corpus/lyrics_hindi.csv 1000000
get "https://raw.githubusercontent.com/starry91/Lyric-Generator/master/data/songdata.csv" \
    data/corpus/songdata.csv 30000000

echo "[7] normalize"
export PYTHONPATH=src
python - <<'PY'
import json, os, re
C = "data/corpus"

def write(name, lines):
    with open(os.path.join(C, name), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    print(f"  wrote {name}: {len(lines):,} lines")

p = os.path.join(C, "raw_quotes.json")
if os.path.exists(p):
    try:
        qs = [d.get("quoteText", d.get("quote", "")).replace("\n", " ")
              for d in json.load(open(p, encoding="utf-8", errors="ignore")) if d.get("quoteText") or d.get("quote")]
        write("quotes_big.txt", qs)
    except Exception as e:
        print("  quotes:", e)

p = os.path.join(C, "raw_bible.json")
if os.path.exists(p):
    try:
        data = json.load(open(p, encoding="utf-8", errors="ignore"))
        verses = []
        for book in data:
            for ch in book.get("chapters", []):
                parts = ch if isinstance(ch, list) else [ch]
                verses.extend([v.strip() for v in parts if isinstance(v, str) and v.strip()])
        write("scripture_bible.txt", verses)
    except Exception as e:
        print("  bible:", e)

p = os.path.join(C, "raw_gita.json")
if os.path.exists(p):
    try:
        data = json.load(open(p, encoding="utf-8", errors="ignore"))
        out = []
        def walk(o):
            if isinstance(o, dict):
                for v in o.values(): walk(v)
            elif isinstance(o, list):
                for v in o: walk(v)
            elif isinstance(o, str) and 30 <= len(o) <= 400:
                out.append(o.replace("\n", " ").strip())
        walk(data)
        write("scripture_gita.txt", out)
    except Exception as e:
        print("  gita:", e)

import csv
for src, dst, col in (("lyrics_hindi.csv", "lyrics_hi.txt", "Lyrics"),
                      ("songdata.csv", "lyrics_en.txt", "text")):
    p = os.path.join(C, src)
    if os.path.exists(p):
        try:
            out = []
            with open(p, encoding="utf-8", errors="ignore", newline="") as fh:
                for row in csv.DictReader(fh):
                    t = (row.get(col) or "").replace("\n", " ").replace("\r", " ").strip()
                    if len(t) > 20:
                        out.append(t)
            write(dst, out)
        except Exception as e:
            print("  lyrics", src, e)
PY

echo "[8] corpus inventory"
ls -la data/corpus/*.txt 2>/dev/null | awk '{printf "  %-30s %8.1f MB\n", $9, $5/1048576}'
du -sh data/corpus | sed 's/^/  total: /'
echo "  sources failed: $FAIL (safe to ignore)"
