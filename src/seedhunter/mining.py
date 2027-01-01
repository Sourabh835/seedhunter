"""seedhunter.mining — pull fresh public text that may contain real phrases.

Recovery phrases leak constantly: people paste them into Reddit threads asking
for help, paste sites, gists. Watched continuously this is the only source that
produces *live* candidates rather than old ones.
"""
from __future__ import annotations
from . import net

import json
import re
import subprocess
import sys
import urllib.request
from typing import Iterator

from . import core

UA = {"User-Agent": "Mozilla/5.0 (compatible; seedhunter/1.0)"}
MAP = core.surface_map()
WL = core.wordlist()

REDDIT_SUBS = ["CryptoCurrency", "Bitcoin", "ethereum", "Metamask", "CoinBase",
               "solana", "CryptoHelp", "BitcoinBeginners"]
PASTE_SITES = [
    ("pastebin", "https://pastebin.com/archive", r'href="/([A-Za-z0-9]{8})"',
     "https://pastebin.com/raw/{}"),
    ("rentry", "https://rentry.co/", r'href="/([A-Za-z0-9_]{6,20})"', None),
]


def _get(url: str, timeout: int = 20, raw: bool = False):
    req = urllib.request.Request(url, headers=UA)
    with net.urlopen(req, timeout=timeout) as r:
        data = r.read(400_000)
    return data if raw else data.decode("utf-8", "ignore")


def phrases_from_text(text: str, min_tokens: int = 11) -> Iterator[tuple[int, ...]]:
    """Find runs of wordlist-mappable words and yield completed 12-word phrases.

    Any 11-word run is completed with the checksum-forced 12th word, so even a
    snippet somebody posted as "half of my phrase" becomes a real candidate.
    """
    run: list[int] = []
    for raw in re.findall(r"[A-Za-z]+", text):
        i = core.normalise_word(raw)
        if i is None:
            if len(run) >= min_tokens:
                yield from _emit(run)
            run = []
        else:
            run.append(i)
            if len(run) >= 12:
                yield from _emit(run)
                run = run[-11:]
    if len(run) >= min_tokens:
        yield from _emit(run)


def _emit(run: list[int]) -> Iterator[tuple[int, ...]]:
    if len(run) >= 12:
        yield tuple(run[-12:])
    if len(run) >= 11:
        tail = run[-11:]
        yield tuple(tail + [core.repair_last_word(tail)])


def reddit() -> Iterator[tuple[tuple[int, ...], str, float]]:
    import time

    for sub in REDDIT_SUBS:
        url = (f"https://www.reddit.com/r/{sub}/search.json?q=%22seed+phrase%22"
               f"&restrict_sr=1&sort=new&limit=50&t=month")
        try:
            d = json.loads(_get(url))
        except Exception as exc:
            print(f"  reddit/{sub}: {exc}", file=sys.stderr)
            continue
        for child in d.get("data", {}).get("children", []):
            blob = json.dumps(child.get("data", {}))
            for ph in phrases_from_text(blob):
                yield ph, "mining/reddit", 0.90
        time.sleep(1.2)


def pastes(limit: int = 60) -> Iterator[tuple[tuple[int, ...], str, float]]:
    for name, index_url, link_re, raw_fmt in PASTE_SITES:
        if not raw_fmt:
            continue
        try:
            html = _get(index_url)
        except Exception as exc:
            print(f"  {name}: {exc}", file=sys.stderr)
            continue
        ids = re.findall(link_re, html)[:limit]
        for pid in ids:
            try:
                body = _get(raw_fmt.format(pid))
            except Exception:
                continue
            for ph in phrases_from_text(body):
                yield ph, f"mining/{name}", 0.90


def github_code(query: str = '"mnemonic" filename:.env', limit: int = 50):
    """Uses the gh CLI when it is authenticated (code search needs auth)."""
    try:
        out = subprocess.run(["gh", "api", "-X", "GET", "search/code", "-f", f"q={query}",
                              "--jq", ".items[:%d][].path" % limit],
                             capture_output=True, text=True, timeout=90)
        if out.returncode != 0:
            print(f"  gh: {out.stderr.strip()[:120]}", file=sys.stderr)
            return
        print(f"  gh: {len(out.stdout.splitlines())} paths (contents need per-repo fetch)")
    except Exception as exc:
        print(f"  gh unavailable: {exc}", file=sys.stderr)


def mine_all(max_pastes: int = 60) -> Iterator[tuple[tuple[int, ...], str, float]]:
    yield from pastes(max_pastes)
    yield from reddit()
