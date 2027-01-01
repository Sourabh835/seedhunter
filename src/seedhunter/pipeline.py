"""seedhunter.pipeline — the hot loop: phrase -> seed -> address -> bloom.

Checksum and bloom both fail fast, so ~94% of candidates cost only a SHA256.
Every candidate is one derivation per chain in scope; the bloom lookup is a RAM
compare, never a network call. Hits go to the DB and are verified separately.
"""
from __future__ import annotations

import multiprocessing as mp
import os
import re
import threading
import sys
import time

from . import core, store as store_mod
from .bloom import Bloom

BATCH = 1024
FILTERS: dict[str, Bloom] = {}
TOKENS: dict[str, Bloom] = {}  # optional <family>_tokens.npy (USDT/USDC holders)
CHAINS: list[core.Chain] = []
_quiet = False
_last_empty = 0.0


def _family(name: str) -> str:
    if name.startswith("btc"):
        return "btc"
    if name.startswith("ltc"):
        return "ltc"
    if name.startswith("sol"):
        return "sol"
    return name


def resolve_chains(scope: str, filter_paths: dict[str, str]) -> tuple[list[core.Chain], dict[str, str]]:
    """A filter may be keyed by exact chain (btc84) or by family (btc)."""
    chains, paths = [], {}
    for ch in core.chain_set(scope):
        fam = _family(ch.name)
        p = filter_paths.get(ch.name) or filter_paths.get(fam)
        if p:
            chains.append(ch)
            paths[ch.name] = p
    return chains, paths


def _init(store_path: str, filter_paths: dict[str, str], scope: str, quiet: bool):
    global FILTERS, CHAINS, _quiet
    _quiet = quiet
    chains, paths = resolve_chains(scope, filter_paths)
    if not chains:
        raise SystemExit(f"no chain with a loaded filter in scope={scope}; have {list(filter_paths)}")
    for name, path in paths.items():
        FILTERS[name] = Bloom.load(path)
        tpath = re.sub(r"_(funded|spendable)\.npy$", "_tokens.npy", path)
        if tpath != path and name not in TOKENS and os.path.exists(tpath):
            try:
                TOKENS[name] = Bloom.load(tpath)
            except Exception as exc:  # noqa: BLE001 - token filter must never kill a run
                print(f"   !! token filter {name} not loaded: {exc}", flush=True)
    CHAINS = chains
    global _st
    _st = store_mod.Store(store_path)
    if quiet:
        sys.stderr = open(os.devnull, "w")


def _alert_bg(phrase: str, addr: str, chain: str, source: str, pp: str = "") -> None:
    from . import notify as notify_mod
    from . import verify as _verify
    btxt, tag = "", ""
    try:
        btxt = _verify.fmt_probe(chain, _verify.probe(chain, addr))
        if "[" in btxt:
            tag = btxt.split("[", 1)[1].split("]", 1)[0]
    except Exception:  # noqa: BLE001
        pass
    try:
        notify_mod.hit(phrase, addr, chain, source, balance=btxt, status=tag, passphrase=pp)
    except Exception:  # noqa: BLE001
        pass


def _work(deadline: float, max_n: int) -> tuple[int, int, int]:
    """Returns (phrases, derivations, hits)."""
    from . import notify as notify_mod

    st = _st
    phrases = derived = hits = 0
    last_ping = 0.0
    extra_pps = [x for x in os.environ.get("SEEDHUNTER_PASSPHRASES", "").split(",") if x]
    while phrases < max_n:
        if deadline and time.time() > deadline:
            break
        batch = st.pick(BATCH)
        if not batch:
            time.sleep(0.4)
            if not st.counts()["pending"]:
                break
            continue
        done_ids, hit_ids = [], []
        for cid, wblob, source in batch:
            idxs = store_mod.unpack(wblob)
            if not core.checksum_ok(idxs):
                done_ids.append(cid)
                continue
            phrase = " ".join(core.wordlist()[i] for i in idxs)
            phrases += 1
            for pp in [""] + extra_pps:
                seed = core.to_seed(phrase, pp)
                for ch in CHAINS:
                    addr = ch.address(ch.priv(seed))
                    derived += 1
                    if addr in FILTERS[ch.name] or (ch.name in TOKENS and addr in TOKENS[ch.name]):
                        st.add_hit(idxs, phrase, ch.name, addr, source, passphrase=pp)
                        hits += 1
                        if not _quiet:
                            # probe + telegram must never block the search loop
                            threading.Thread(target=_alert_bg,
                                             args=(phrase, addr, ch.name, source, pp),
                                             daemon=True).start()
            done_ids.append(cid)
        st.mark(done_ids, 1)
        if hit_ids:
            st.mark(hit_ids, 3, where_status=1)
    return phrases, derived, hits


def run(store_path: str, filter_paths: dict[str, str], scope: str = "both",
        workers: int = 2, seconds: int = 0, max_n: int = 0,
        quiet: bool = False) -> dict:
    st = store_mod.Store(store_path)
    before = st.counts()
    if before["pending"] == 0:
        # workers spin here while the main thread generates the next batch;
        # one line per minute is enough, the queue refills on its own.
        global _last_empty
        now = time.time()
        if now - _last_empty > 60:
            _last_empty = now
            print("queue empty — waiting for refill (cli topup is generating)",
                  file=sys.stderr, flush=True)
        time.sleep(2)
        return {"phrases": 0, "derived": 0, "hits": 0, "secs": 0.0}
    deadline = time.time() + seconds if seconds else 0
    per_worker_max = max_n if max_n else 10 ** 15
    t0 = time.time()
    ctx = mp.get_context("spawn")
    procs = []
    for _ in range(workers):
        p = ctx.Process(target=_worker_entry, args=(store_path, filter_paths, scope, quiet, deadline, per_worker_max))
        p.start()
        procs.append(p)
    _chains, _ = resolve_chains(scope, filter_paths)
    print(f"workers={workers} scope={scope} chains={[c.name for c in _chains]} "
          f"filters={sorted({os.path.basename(p) for p in filter_paths.values()})} "
          f"pending={before['pending']:,}", file=sys.stderr)
    tot = [0, 0, 0]
    try:
        while any(p.is_alive() for p in procs):
            time.sleep(5)
            now = st.counts()
            rate = (now["done"] - before["done"]) / max(time.time() - t0, 1e-9)
            print(f"  done={now['done']:,} pending={now['pending']:,} hits={now['hits']} "
                  f"({rate:.0f} phrase/s)", file=sys.stderr, flush=True)
    except KeyboardInterrupt:
        print("stopping…", file=sys.stderr)
        for p in procs:
            p.terminate()
    for p in procs:
        p.join(timeout=15)
    after = st.counts()
    out = {"phrases": after["done"] - before["done"], "derived": tot[1],
           "hits": after["hits"] - before["hits"], "secs": round(time.time() - t0, 1)}
    print(f"finished: {out['phrases']:,} phrases in {out['secs']}s "
          f"= {out['phrases']/max(out['secs'],1e-9):.1f}/s, hits={out['hits']}", file=sys.stderr)
    return out


def _worker_entry(store_path, filter_paths, scope, quiet, deadline, max_n):
    _init(store_path, filter_paths, scope, quiet)
    _work(deadline, max_n)
