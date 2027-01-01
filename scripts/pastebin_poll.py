#!/usr/bin/env python3
"""pastebin_poll.py — watch pastebin.com/archive for new pastes, pull phrases.

Pastebin's archive lists only the latest 50 pastes (no pagination), so this is
meant to run every ~15 min: remember which ids were seen, fetch the new ones'
raw text, run seedhunter.seeds.extract (checksum-valid 12/24-word only) and
append the phrases to runtime/pastebin_phrases.txt.

    python scripts/pastebin_poll.py            # one pass
"""
import os
import re
import sys
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "src"))
from seedhunter import seeds  # noqa: E402

RUNTIME = os.path.join(BASE, "runtime")
SEEN = os.path.join(RUNTIME, "pastebin_seen.txt")
PHRASES = os.path.join(RUNTIME, "pastebin_phrases.txt")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def get(url: str, limit: int = 300_000) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(limit).decode("utf-8", "ignore")


def main() -> int:
    os.makedirs(RUNTIME, exist_ok=True)
    seen = set()
    if os.path.exists(SEEN):
        seen = set(open(SEEN, encoding="utf-8").read().split())
    try:
        html = get("https://pastebin.com/archive")
    except Exception as exc:  # noqa: BLE001
        print("archive fetch failed:", exc)
        return 1
    ids = re.findall(r'href="/([A-Za-z0-9]{8})\?source=archive"', html)
    new = [i for i in dict.fromkeys(ids) if i not in seen]
    found = []
    for pid in new:
        try:
            text = get(f"https://pastebin.com/raw/{pid}")
        except Exception:  # noqa: BLE001
            continue
        if not text or "<html" in text[:200].lower():
            continue
        for d in seeds.extract(text):
            found.append((d["phrase"], pid))
    known = set()
    if os.path.exists(PHRASES):
        known = set(open(PHRASES, encoding="utf-8").read().split("\n"))
    with open(PHRASES, "a", encoding="utf-8") as fh, open(SEEN, "a", encoding="utf-8") as sh:
        for ph, pid in found:
            if ph not in known:
                fh.write(ph + "\n")
                known.add(ph)
        for pid in new:
            sh.write(pid + "\n")
    print(f"seen +{len(new)} ids ({len(seen)+len(new)} total) -> {len(found)} phrases "
          f"({len(found) and len({p for p, _ in found} - (known - {p for p, _ in found}))} new)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
