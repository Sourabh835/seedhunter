#!/usr/bin/env python3
"""get_filters.py — download + verify the funded-address bloom filters.

Works on Windows, Colab, Kaggle and any Linux box (stdlib only, no pandas).

    python scripts/get_filters.py --scope all        # every chain in the scope
    python scripts/get_filters.py --families btc eth ltc doge
    python scripts/get_filters.py --base <url>       # override release base URL

Rules:
  * only the chains that exist in SCOPE are fetched (deep = btc+eth);
  * a family with no published filter (404) is skipped with a note, the chain
    simply stays out of the run instead of crashing it;
  * every downloaded file is sha256-checked against scripts/filters.sha256 —
    a truncated filter silently misses every address, so a mismatch re-downloads
    once and otherwise drops that family.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import urllib.request

DEFAULT_BASE = (
    "https://github.com/saadahmed63847-gif/seedhunter/"
    "releases/download/filters-v2"
)
CHUNK = 1 << 20


def families_for_scope(scope: str) -> list[str]:
    """btc84/btc49/btc44 -> 'btc', ltc84/ltc44/ltc49 -> 'ltc', else the name."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
    from seedhunter import core

    def fam(name: str) -> str:
        if name.startswith("btc"):
            return "btc"
        if name.startswith("ltc"):
            return "ltc"
        if name.startswith("sol"):
            return "sol"
        return name

    out: list[str] = []
    for ch in core.chain_set(scope):
        f = fam(ch.name)
        if f not in out:
            out.append(f)
    return out


def known_hashes(path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2:
                    out[os.path.basename(parts[-1].lstrip("*"))] = parts[0]
    return out


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest()


def head_ok(url: str) -> bool:
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "seedhunter"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return 200 <= getattr(r, "status", 200) < 300
    except Exception:
        return False


def download(url: str, dest: str, label: str) -> None:
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "seedhunter"})
    with urllib.request.urlopen(req, timeout=180) as r, open(tmp, "wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            b = r.read(CHUNK)
            if not b:
                break
            fh.write(b)
            got += len(b)
            if total and got // (100 * CHUNK) != (got - len(b)) // (100 * CHUNK):
                print(f"   {label}: {got / 1048576:.0f}/{total / 1048576:.0f} MB", flush=True)
    os.replace(tmp, dest)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scope", default="all")
    ap.add_argument("--families", nargs="*")
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--dir", default="data/filters")
    ap.add_argument("--sha-file", default="scripts/filters.sha256")
    a = ap.parse_args()

    os.makedirs(a.dir, exist_ok=True)
    fams = a.families or families_for_scope(a.scope)
    hashes = known_hashes(a.sha_file)
    ready: list[str] = []
    skipped: list[str] = []

    for fam in fams:
        name = f"{fam}_funded.npy"
        path = os.path.join(a.dir, name)
        side = path + ".json"
        base = a.base.rstrip("/")
        want = hashes.get(name)

        # already there? keep it only if it hashes right
        if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
            if (not want) or sha256_file(path) == want:
                if not os.path.exists(side) and head_ok(f"{base}/{name}.json"):
                    download(f"{base}/{name}.json", side, fam)
                if os.path.exists(side):
                    print(f"   filter present: {fam} ({os.path.getsize(path) / 1048576:.1f} MB)")
                    ready.append(fam)
                    continue
            print(f"   filter corrupt/outdated: {fam} - refetching")
            os.remove(path)

        if not head_ok(f"{base}/{name}"):
            print(f"   no filter published for {fam} yet - chain skipped")
            skipped.append(fam)
            continue

        try:
            print(f"   downloading filter {fam} ({name}) ...", flush=True)
            download(f"{base}/{name}", path, fam)
            if want and sha256_file(path) != want:
                print(f"   sha256 mismatch for {fam} - retrying once")
                os.remove(path)
                download(f"{base}/{name}", path, fam)
                if sha256_file(path) != want:
                    print(f"   !! sha256 still bad for {fam} - skipping")
                    os.remove(path)
                    skipped.append(fam)
                    continue
            if not os.path.exists(side):
                download(f"{base}/{name}.json", side, fam)
        except Exception as exc:  # network hiccup on one family must not kill the run
            print(f"   !! {fam} download failed: {exc}")
            for p in (path, path + ".part"):
                if os.path.exists(p):
                    os.remove(p)
            skipped.append(fam)
            continue

        print(f"   filter ok: {fam} ({os.path.getsize(path) / 1048576:.0f} MB, sha256 OK)")
        ready.append(fam)

    # optional spendable-only filter (e.g. sol_spendable.npy) - smaller, and
    # it removes nonce/program-owned hits before they are ever alerted
    for fam in list(ready):
        sname = f"{fam}_spendable.npy"
        spath = os.path.join(a.dir, sname)
        sside = spath + ".json"
        base = a.base.rstrip("/")
        if os.path.exists(spath) or not head_ok(f"{base}/{sname}"):
            continue
        print(f"   downloading spendable filter {fam} ({sname}) ...", flush=True)
        try:
            download(f"{base}/{sname}", spath, fam)
            want_s = hashes.get(sname)
            if want_s and sha256_file(spath) != want_s:
                print(f"   sha256 mismatch for {sname} - removed")
                os.remove(spath)
                continue
            if not os.path.exists(sside) and head_ok(f"{base}/{sname}.json"):
                download(f"{base}/{sname}.json", sside, fam)
        except Exception as exc:  # noqa: BLE001
            print(f"   !! spendable filter {fam} failed: {exc}")
            for p in (spath, spath + ".part"):
                if os.path.exists(p):
                    os.remove(p)

    # optional token-holder filter next to the native one (USDT/USDC addresses)
    for fam in list(ready):
        tname = f"{fam}_tokens.npy"
        tpath = os.path.join(a.dir, tname)
        tside = tpath + ".json"
        base = a.base.rstrip("/")
        have = os.path.exists(tpath)
        if not have and not head_ok(f"{base}/{tname}"):
            continue
        try:
            if not have:
                print(f"   downloading token filter {fam} ({tname}) ...", flush=True)
                download(f"{base}/{tname}", tpath, fam)
                want_t = hashes.get(tname)
                if want_t and sha256_file(tpath) != want_t:
                    print(f"   sha256 mismatch for {tname} - removed")
                    os.remove(tpath)
                    continue
            # Bloom.load() always reads <file>.json next to the filter: fetch it too
            if not os.path.exists(tside) and head_ok(f"{base}/{tname}.json"):
                download(f"{base}/{tname}.json", tside, fam)
                print(f"   token filter meta ok: {fam}", flush=True)
            if not os.path.exists(tside):
                print(f"   !! token filter {fam} has no meta json - skipped")
                os.remove(tpath) if os.path.exists(tpath) else None
        except Exception as exc:  # noqa: BLE001
            print(f"   !! token filter {fam} failed: {exc}")
            for p in (tpath, tpath + ".part", tside, tside + ".part"):
                if os.path.exists(p):
                    os.remove(p)

    print(f"filters ready: {', '.join(ready) if ready else '-'}"
          + (f" | skipped (no filter): {', '.join(skipped)}" if skipped else ""))
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
