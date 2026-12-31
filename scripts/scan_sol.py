#!/usr/bin/env python3
"""scan_sol.py — direct Solana scan of a phrase corpus (no bloom filter needed).

Solana's getMultipleAccounts returns the balance of up to 100 addresses per
call, so the whole weak corpus can be checked directly: phrase -> 3 SOL paths
(Phantom m/44'/501'/0'/0', Sollet m/44'/501'/0', account-1 m/44'/501'/1'/0')
-> ed25519 pubkey -> base58 address -> batched RPC -> lamports > 0 = HIT.

    python scripts/scan_sol.py                              # weak corpus (262k)
    python scripts/scan_sol.py --file list.txt --workers 4
    python scripts/scan_sol.py --text "abandon ... about"   # acceptance: 2.63 SOL

Output: runtime/sol_hits.txt (phrase, path, address, lamports)
"""
import argparse
import gzip
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "src"))
from seedhunter import core  # noqa: E402

RUNTIME = os.path.join(BASE, "runtime")
RPCS = ["https://api.mainnet-beta.solana.com"]
CHAINS = core.chain_set("sol")           # sol, sol_legacy, sol_acc1
PER_CALL = 100
CHUNK = PER_CALL // len(CHAINS)          # 33 phrases -> 99 addresses


def derive(phrases):
    """[(phrase, chain_name, address)] for a chunk of phrases."""
    out = []
    for ph in phrases:
        seed = core.to_seed(ph)
        for ch in CHAINS:
            out.append((ph, ch.name, ch.address(ch.priv(seed))))
    return out


def rpc_balances(addrs, retries=6):
    """lamports per address (None if account missing); retries on 429/5xx."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getMultipleAccounts",
                       "params": [addrs, {"encoding": "base64",
                                          "dataSlice": {"offset": 0, "length": 0}}]}).encode()
    for attempt in range(retries):
        url = RPCS[attempt % len(RPCS)]
        try:
            req = urllib.request.Request(url, data=body,
                                         headers={"Content-Type": "application/json",
                                                  "User-Agent": "Mozilla/5.0 seedhunter"})
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.load(r)
            if "error" in d:
                msg = str(d["error"].lower())
                if "rate" in msg or "many" in msg or "limit" in msg:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise RuntimeError(str(d["error"])[:200])
            vals = d["result"]["value"]
            return [(v or {}).get("lamports") if v else None for v in vals]
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503, 504):
                time.sleep(2 * (attempt + 1))
                continue
            raise
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"rpc retry {attempt}: {exc}\n")
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("rpc failed after retries")


def load_phrases(a):
    if a.text:
        return [a.text.strip()]
    if a.file:
        return [ln.strip() for ln in open(a.file, encoding="utf-8", errors="ignore") if ln.strip()]
    path = os.path.join(BASE, "data", "corpus", "weak_phrases.txt.gz")
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="ignore") as fh:
        return [ln.strip() for ln in fh if ln.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text")
    ap.add_argument("--file")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    phrases = load_phrases(a)
    if a.limit:
        phrases = phrases[:a.limit]
    print(f"phrases: {len(phrases):,} x {len(CHAINS)} paths ({', '.join(c.name for c in CHAINS)}) "
          f"= {len(phrases)*len(CHAINS):,} addresses", flush=True)

    chunks = [phrases[i:i + CHUNK] for i in range(0, len(phrases), CHUNK)]
    hits, checked, t0 = [], 0, time.time()
    os.makedirs(RUNTIME, exist_ok=True)
    out = open(os.path.join(RUNTIME, "sol_hits.txt"), "a", encoding="utf-8")

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        derived = ex.map(derive, chunks)
        for chunk_rows in derived:
            addrs = [r[2] for r in chunk_rows]
            lams = rpc_balances(addrs)
            for (ph, name, addr), lam in zip(chunk_rows, lams):
                if lam and lam > 0:
                    hits.append((ph, name, addr, lam))
                    print(f"  HIT {lam/1e9:.9f} SOL  {name}  {addr}  | {ph}", flush=True)
                    out.write(f"{lam}\t{name}\t{addr}\t{ph}\n")
                    out.flush()
            checked += len(chunk_rows)
            if checked % 3300 < 100:
                el = max(time.time() - t0, 0.001)
                print(f"  {checked:,} addresses  hits={len(hits)}  {checked/el:.0f}/s", flush=True)
    out.close()
    print(f"DONE: {checked:,} addresses in {(time.time()-t0)/60:.1f} min -> {len(hits)} hit(s); "
          f"saved runtime/sol_hits.txt")


if __name__ == "__main__":
    main()
