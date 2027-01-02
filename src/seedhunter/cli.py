"""seedhunter.cli — command line entry point."""
from __future__ import annotations

import argparse
import glob
import json
import os
import random
import sqlite3
import sys
import time

from . import core, generators as G, pipeline, verify
from .store import Store

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB = os.environ.get("SEEDHUNTER_DB") or os.path.join(BASE, "runtime", "seedhunter.db")
FILTER_DIR = os.path.join(BASE, "data", "filters")
CORPUS = os.path.join(BASE, "data", "corpus")


def discover_filters() -> dict[str, str]:
    """One filter per chain: the biggest wins, so test filters can never shadow
    the real one (btc_funded = 57M addresses, not a 9-address test file)."""
    best: dict[str, tuple[int, str]] = {}
    for p in sorted(glob.glob(os.path.join(FILTER_DIR, "*.npy"))):
        base = os.path.basename(p)
        if any(t in base for t in ("canary", "nofn")) and not os.environ.get("SEEDHUNTER_INCLUDE_TEST"):
            continue
        meta_path = p + ".json"
        if not os.path.exists(meta_path):
            continue
        with open(meta_path, encoding="utf-8") as fh:
            meta = json.load(fh)
        chain = meta.get("chain")
        if not chain:
            low = base.lower()
            chain = next((t for t in ("eth", "btc", "ltc", "doge", "trx") if t in low), None)
            if not chain:
                continue
        count = int(meta.get("count") or 0)
        if chain not in best or count > best[chain][0]:
            best[chain] = (count, p)
    out = {k: v[1] for k, v in best.items()}
    # a *_spendable filter (only addresses the seed key can move) wins over the
    # bigger *_funded one: it drops nonce / program-owned accounts up front
    for p in sorted(glob.glob(os.path.join(FILTER_DIR, "*_spendable.npy"))):
        mp = p + ".json"
        if not os.path.exists(mp):
            continue
        try:
            ch = json.load(open(mp, encoding="utf-8")).get("chain")
        except Exception:
            ch = None
        if ch:
            out[ch] = p
    return out


def corpus(pattern: str = "*.txt", max_mb: int = 20) -> list[str]:
    """Corpus files for the text generators.

    Skips very large files (RockYou, 133 MB) — that one is read by the breach
    generator, and letting the n-gram re-read it makes every refill 40x slower.
    """
    out = []
    for p in sorted(glob.glob(os.path.join(CORPUS, pattern))):
        try:
            if os.path.getsize(p) > max_mb * 1024 * 1024:
                continue
        except OSError:
            continue
        out.append(p)
    return out


# ------------------------------------------------------------------- gen

def cmd_gen(a) -> int:
    import itertools

    st = Store(a.db)
    total = 0
    lim = a.limit or 10 ** 12

    def add_batch(it, label):
        nonlocal total
        n = st.add_many(itertools.islice(it, lim))
        total += n
        print(f"  {label}: +{n:,}")
        return n

    if a.patterns:
        add_batch(G.patterns(), "structural patterns")
    if a.weak:
        wp = "data/corpus/weak_phrases.txt.gz"
        if not os.path.exists(wp):
            wp = "data/corpus/weak_phrases.txt"
        add_batch(G.weak_phrases(wp), "known weak phrases")
    for tag, pat in (("quote", "quotes*.txt"), ("scripture", "scripture*.txt"),
                     ("lyrics", "lyrics*.txt"), ("text", "text*.txt")):
        files = sorted(set(corpus(pat) + [p for p in a.text if tag in p]))
        if files and (a.all_text or tag in a.sources):
            add_batch(G.from_text(files, tag), f"{tag} corpus ({len(files)} files)")
    if a.repair:
        add_batch(G.from_words_file(a.repair), "human text repair")
    for phrase in a.phrase or []:
        idxs = G.from_phrase(phrase)
        if not idxs:
            print(f"  ! phrase is not 12 wordlist words: {phrase}")
            continue
        add_batch(G.mutations(idxs, limit_per_depth=a.mut_depth), "mutation")
        add_batch(G.permutations(idxs), "permutation")
        add_batch([(idxs, "seed", 1.0)], "seed itself")
    for path in a.set or []:
        words = open(path, encoding="utf-8").read().split()
        idxs = [i for i in (core.normalise_word(w) for w in words) if i is not None]
        add_batch(G.permutations(idxs), "permutation (set)")
    for path in a.breach or []:
        add_batch(G.from_breach([path]), "breach")
    for path in a.corpus_markov or []:
        add_batch(G.markov([path], n=a.markov_n), "markov")
    if a.llm:
        add_batch(G.llm_phrases(n=a.llm_n), "llm")
    if a.mine:
        from . import mining
        add_batch(mining.mine_all(max_pastes=a.mine_pastes), "public mining")
    if a.remix:
        pools = a.remix_pool or ["data/corpus/weak_phrases.txt.gz",
                                 "runtime/gh_phrases.txt",
                                 "runtime/pastebin_phrases.txt",
                                 "runtime/remix_pool.txt"]
        pools = [p for p in pools if os.path.exists(p)]
        add_batch(G.remix(pools, n=a.remix), "remix")

    c = st.counts()
    print(f"added {total:,} candidates  (queue pending={c['pending']:,}, total={c['total']:,})")
    return 0


def topup(st, target: int, markov_n: int = 100_000, seed: int | None = None) -> int:
    """Keep the phrase supply from ever running dry.

    Uses a date-seeded n-gram over every corpus file, so each refill explores a
    different slice of the same human distribution.
    """
    if st.counts()["pending"] >= target:
        return 0
    # Highest-value supply first: known weak / test-vector / leaked mnemonics.
    # They are finite (~262k) and get consumed once, so later refills fall through
    # to markov naturally.
    # Every weak*.txt / weak*.txt.gz file is a supply of known-weak mnemonics,
    # so a new leaked list only needs to be dropped into data/corpus/.
    wps = sorted(glob.glob("data/corpus/weak*.txt") + glob.glob("data/corpus/weak*.txt.gz"))
    for wp in wps:
        if not os.path.exists(wp):
            continue
        add0 = st.add_many(G.weak_phrases(wp))
        if add0:
            print(f"[weak] +{add0:,} {os.path.basename(wp)}")
    files = corpus()
    # Markov needs natural language. A dictionary (words_alpha) or a password
    # dump (rockyou) teaches degenerate n-grams like "jacket jacket jacket ...".
    nl = [f for f in files
          if any(k in os.path.basename(f).lower()
                 for k in ("scripture", "quotes", "lyrics"))
          and os.path.getsize(f) > 100_000]
    if nl:
        files = nl
    if not files:
        return 0
    # random per call: an hour seed replays the same stream, so a refill after the
    # queue drained added ~0 new rows and the workers went idle ("queue empty").
    seed = seed if seed is not None else random.randrange(1 << 40)
    added = 0
    t0 = time.time()
    for _ in range(60):
        n = st.add_many(G.markov(files, n=markov_n, seed=seed + added))
        added += n
        # stop when the target is met, when this corpus/order is saturating, or
        # cap at 10 minutes — a refill must never stall the search loop, but it
        # must out-produce one 15-minute search chunk (~530k) several times over.
        if n < markov_n * 0.05 or st.counts()["pending"] >= target or time.time() - t0 > 600:
            break
    # Corpus saturated (small text files) — fall back to shape generators so the
    # queue never runs dry mid-run. Random word picks keep the space fresh.
    if added < target * 0.05:
        for _ in range(200):
            i = [random.randrange(2048) for _ in range(11)]
            added += st.add_many(G._complete11(list(i), 0.0, "fallback"))
            added += st.add_many(G.permutations(i))
    return added


# ------------------------------------------------------------------- run

# ------------------------------------------------------------------- prune

def prune(db: str, keep: int = 2_000_000) -> int:
    """Drop old finished rows so long daily runs don't fill the disk.

    `hits` live in their own table, so deleting finished candidates never loses a
    find. 2M rows ~ 250 MB; keeping the newest 2M caps growth to a few hundred MB.
    """
    con = sqlite3.connect(db, timeout=60)
    try:
        n = con.execute("SELECT COUNT(*) FROM cand WHERE status=1").fetchone()[0]
        margin = min(200_000, keep)  # hysteresis: avoid pruning on every chunk
        if n <= keep + margin:
            return 0
        row = con.execute(
            "SELECT id FROM cand WHERE status=1 ORDER BY id DESC LIMIT 1 OFFSET ?", (keep,)
        ).fetchone()
        if not row:
            return 0
        d = con.execute("DELETE FROM cand WHERE status=1 AND id < ?", (row[0],)).rowcount
        con.commit()
        return d
    finally:
        con.close()


def cmd_prune(a) -> int:
    d = prune(a.db, a.keep)
    print(f"pruned {d:,} finished rows (kept newest {a.keep:,})")
    c = Store(a.db).counts()
    print(f"total={c['total']:,} pending={c['pending']:,} done={c['done']:,} hits={c['hits']:,}")
    return 0


def cmd_run(a) -> int:
    if getattr(a, "shuffle", False):
        os.environ["SEEDHUNTER_SHUFFLE"] = "1"
    filters = discover_filters()
    if not filters:
        print("no filters in data/filters — run scripts/build_btc_filter.sh first")
        return 2
    # Silence is dangerous: resolve_chains() only keeps chains that have a
    # filter, so a chain with no filter is not derived at all. Say so out loud.
    def _fam(n: str) -> str:
        if n.startswith("ltc"):
            return "ltc"
        if n.startswith("btc"):
            return "btc"
        if n.startswith("sol"):
            return "sol"
        return n
    try:
        scope_chains = [c.name for c in core.chain_set(a.scope)]
    except Exception:
        scope_chains = []
    missing = [c for c in scope_chains if not (c in filters or _fam(c) in filters)]
    if missing:
        print(f"note: no filter for {', '.join(missing)} — these chains are NOT searched",
              flush=True)
    try:
        from . import notify as _nt
        _ch = _nt.channels()
        if _ch:
            print(f"   alerts: {_ch} (SPENDABLE -> instant message; locked -> digest every "
                  f"{int(float(os.environ.get('ALERT_DIGEST_SECS', '900'))/60)} min, "
                  f"ALERT_DEGRADED=1 for each)", flush=True)
        else:
            print("   alerts: NONE - hits only go to runtime/alerts.log "
                  "(fix: cli notify --token <bot_token> --chat <chat_id>)", flush=True)
    except Exception:
        pass
    if a.chain:
        want = set(a.chain.split(","))
        filters = {k: v for k, v in filters.items() if k in want}
    st = Store(a.db)
    # Long runs refill in 15-minute chunks: the phrase supply is topped up from
    # the main thread (no sqlite locking) and the search never idles.
    end = time.time() + a.seconds
    hits = 0
    while True:
        left = end - time.time()
        if left <= 1:
            break
        if a.topup:
            n = topup(st, a.topup)
            if n:
                c = st.counts()
                print(f"[refill] +{n:,} candidates  pending={c['pending']:,}  total={c['total']:,}",
                      flush=True)
        chunk = min(900, left)
        out = pipeline.run(a.db, filters, a.scope, a.workers, chunk, a.max, a.quiet)
        hits += out.get("hits", 0)
        done_total = out.get("done", 0)
        if done_total and done_total % 200000 < 1000:
            d = prune(a.db, 2_000_000)
            if d:
                print(f"[prune] dropped {d:,} finished rows (hits kept)", flush=True)
        if a.max and done_total >= a.max:
            break
    if a.auto_verify and hits:
        verify.verify_pending(a.db, limit=a.auto_verify)
    return 0


def cmd_export(a) -> int:
    """Dump pending/latest candidates as readable phrases, in search order."""
    st = Store(a.db)
    rows = st.db.execute(
        "SELECT w, source, score FROM cand WHERE status=0 ORDER BY score DESC, id LIMIT ?",
        (a.n,)).fetchall()
    out = []
    wl = core.wordlist()
    for wblob, source, score in rows:
        from .store import unpack
        out.append(f"{score:.3f}\t{source}\t" + " ".join(wl[i] for i in unpack(wblob)))
    text = "\n".join(out)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print(f"wrote {len(out)} phrases -> {a.out}")
    else:
        print(text)
    return 0


def cmd_coverage(a) -> int:
    """What this bot can and cannot find."""
    print("""SUPPORTED (one engine, standard BIP39 + BIP32 — wallet brand does
not matter, only the standard does):
  MetaMask, Trust Wallet, Ledger, Trezor, Exodus, Atomic, Coinomi, imToken,
  TokenPocket, SafePal, MathWallet, BlueWallet, Electrum v2, Bitcoin Core HD,
  Guarda, BitPay, Mycelium(SegWit), Wallet of Satoshi
  chains: BTC 44'/49'/84', ETH 60', LTC 2', DOGE 3', TRX 195'
  wordlists: BIP39 en (2048), Electrum v1 (1626), Monero legacy (1626), SLIP-39 (1024)

NOT COVERED (different scheme, needs another engine):
  Solana/Phantom (ed25519 SLIP-0010 501'), Monero 25-word, SLIP-39 Shamir,
  legacy Electrum v1 derivation, Bitcoin Core wallet.dat (password, not phrase),
  Multibit, 2FA/Passphrase-encrypted exchange accounts
""")
    return 0


def cmd_verify(a) -> int:
    from . import notify
    n = verify.verify_pending(a.db, limit=a.limit, notify=notify,
                              deep=getattr(a, "deep", False))
    print(f"confirmed live: {n}")
    return 0


def cmd_harvest(a) -> int:
    import time as _time
    from . import seeds
    from .bloom import Bloom
    if getattr(a, "file", None):
        text = open(a.file, encoding="utf-8", errors="ignore").read()
    elif getattr(a, "text", None):
        text = a.text
    else:
        text = sys.stdin.read()
    found = seeds.extract(text, include_tests=a.include_tests)
    skipped = len(seeds.extract(text, include_tests=True)) - len(found)
    print(f"phrases found: {len(found):,}  (test/demo vectors skipped: {skipped:,})")
    if a.limit:
        found = found[:a.limit]
    os.makedirs("runtime", exist_ok=True)
    with open("runtime/harvest_seeds.txt", "w", encoding="utf-8") as fh:
        for it in found:
            fh.write(it["phrase"] + "\n")
    if not found:
        return 0
    if a.no_check:
        print("seeds saved: runtime/harvest_seeds.txt")
        return 0
    accounts = tuple(int(x) for x in a.accounts.split(","))
    chains = tuple(x.strip() for x in a.chains.split(",")) if a.chains else seeds.DEFAULT_CHAINS
    filters = {}
    for chain, path in discover_filters().items():
        if chain == "eth":
            continue          # eth filter is a partial snapshot -> probe instead of trusting it
        try:
            filters[chain] = Bloom.load(path)
        except Exception:
            pass
    t0 = _time.time()
    hits = []
    for i, item in enumerate(found, 1):
        hits += seeds.check([item], chains=chains, accounts=accounts, filters=filters)
        if i % 200 == 0:
            print(f"  checked {i:,}/{len(found):,}  hits={len(hits)}  {i/(_time.time()-t0):.0f}/s")
    print(f"checked {len(found):,} seeds in {(_time.time()-t0):.0f}s -> {len(hits)} funded/used")
    for h in hits:
        print(f"  {'LIVE' if h['live'] else 'used'} {h['chain']:6} {h['address']}  bal={h['balance']} "
              f"recv={h['received']} tx={h['tx']}  | {h['phrase']}")
    with open("runtime/harvest_hits.txt", "a", encoding="utf-8") as fh:
        for h in hits:
            fh.write(f"{'LIVE' if h['live'] else 'used'}\t{h['chain']}\t{h['address']}\t{h['balance']}\t"
                     f"{h['received']}\t{h['tx']}\t{h['phrase']}\n")
    return 0


def cmd_check(a) -> int:
    from . import checker
    if getattr(a, "file", None):
        text = open(a.file, encoding="utf-8", errors="ignore").read()
    elif getattr(a, "text", None):
        text = a.text
    else:
        text = sys.stdin.read()
    rows = checker.check_text(text, pause=a.pause)
    print(f"\nreport saved: runtime/check_report.txt ({len(rows)} unique addresses)")
    return 0


def cmd_watch(a) -> int:
    from . import notify
    if a.once:
        print(verify.watch_once(a.db, notify=notify, limit=a.limit))
        return 0
    print(f"watching used-but-empty wallets every {a.interval}s (Ctrl+C to stop)")
    while True:
        r = verify.watch_once(a.db, notify=notify, limit=a.limit)
        print(f"[watch {time.strftime('%H:%M:%S')}] checked={r['checked']} live={r['live']}",
              flush=True)
        time.sleep(a.interval)


def cmd_notify(a) -> int:
    from . import notify

    if getattr(a, "find_chat", False):
        cid, who = notify.find_chat(a.token)
        if cid:
            notify.save_cfg({"telegram_chat_id": cid})
            print(f"found chat_id {cid} ({who}) -> saved to data/notify.json")
        else:
            print("no message found. Open the bot in Telegram, press START, then rerun.")
            return 1
    if getattr(a, "chat", None) and a.token:
        notify.save_cfg({"telegram_bot_token": a.token, "telegram_chat_id": a.chat})
        print(f"saved telegram token + chat_id {a.chat} -> data/notify.json")
    if getattr(a, "discord_scan", False):
        ch = notify.discord_channel(a.token)
        if ch:
            notify.save_cfg({"discord_channel_id": ch})
            print(f"found discord channel {ch} -> saved")
        else:
            print("bot is in no server yet (or token missing)")
            return 1

    res = notify.send(a.text or "seedhunter test message — channel works")
    print("channels configured:", notify.channels() or ["(none: logging only)"])
    print("result:", res)
    print(f"log: {notify.LOG}")
    return 0 if (res.get("telegram") or res.get("discord")) else 0


def cmd_stats(a) -> int:
    st = Store(a.db)
    print(json.dumps(st.counts(), indent=2))
    filters = discover_filters()
    for chain, path in filters.items():
        b = __import__("seedhunter.bloom", fromlist=["Bloom"]).Bloom.load(path)
        import math
        fpr = (1 - math.exp(-b.k * b.count / b.n_bits)) ** b.k if b.count else 0.0
        print(f"filter {chain}: {b.count:,} addrs, {b.words.nbytes/1e6:.0f} MB, "
              f"k={b.k} -> false-positive {fpr:.1e}")
    hits = st.all_hits()
    print(f"hits: {len(hits)}")
    for phrase, chain, addr, bal, toks, src, ts in hits[:20]:
        print(f"  [{ts}] {chain} {addr} bal={bal or '?'} src={src}\n    {phrase}")
    return 0


def cmd_init(a) -> int:
    Store(a.db)
    print(f"initialised {a.db}")
    return 0


def cmd_doctor(a) -> int:
    import platform
    import shutil
    import subprocess
    import time
    print("python:", platform.python_version(), "|", platform.platform())
    print("cpu cores:", os.cpu_count())
    if os.name == "nt":
        try:
            import ctypes

            class _MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            _m = _MS()
            _m.dwLength = ctypes.sizeof(_MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(_m))
            print(f"ram: {_m.ullTotalPhys/1e9:.1f} GB total, {_m.ullAvailPhys/1e9:.1f} GB free")
        except Exception:
            pass
    else:
        try:
            for line in open("/proc/meminfo"):
                if line.startswith("MemTotal"):
                    print("ram:", line.split()[1], "kB total")
                    break
        except Exception:
            pass
    try:
        free = shutil.disk_usage(os.path.abspath(a.db)).free / 1e9
        print(f"disk: {free:.1f} GB free")
    except Exception:
        pass
    try:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        rev = subprocess.run(["git", "-C", base, "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=15).stdout.strip()
        print("code:", rev or "?")
    except Exception:
        pass
    print("ed25519:", "PyNaCl (fast)" if core._nacl_seed_keypair is not None
          else "pure-python fallback (SLOW: install PyNaCl -> pip install PyNaCl)")
    print("wordlists:", {k: len(core.wordlist(k)) for k in core.WORDLIST_FILES})
    filters = discover_filters()
    print("filters:", filters)
    print("corpus files:", corpus())
    print("db:", a.db, "exists" if os.path.exists(a.db) else "MISSING")

    # ---- speed -----------------------------------------------------------------
    ph = "abandon " * 11 + "about"
    t = time.time()
    for _ in range(10):
        core.to_seed(ph)
    t_seed = (time.time() - t) / 10 * 1000
    chains, _paths = pipeline.resolve_chains("all", filters)
    seed = core.to_seed(ph)
    t_drv = 0.0
    for c in chains:
        t = time.time()
        for _ in range(5):
            c.address(c.priv(seed))
        d = (time.time() - t) / 5 * 1000
        t_drv += d
        print(f"  {c.name:10} {d:6.2f} ms")
    per = t_seed + t_drv
    print(f"speed: PBKDF2 {t_seed:.1f} ms + {len(chains)} chains {t_drv:.1f} ms = {per:.1f} ms/phrase"
          f" -> {1000 / max(per, 0.001):.0f} phrases/s per worker")
    if per > 30:
        print("  !! slow: a normal machine is 8-20 ms/phrase. Check RAM / CPU steal / antivirus.")
    try:
        from .bloom import Bloom
        p0 = next(iter(filters.values()))
        t = time.time()
        b = Bloom.load(p0)
        print(f"bloom load: {os.path.basename(p0)} in {time.time() - t:.2f} s, lookups/s: ", end="")
        t = time.time()
        for _ in range(2000):
            _ = "test" in b
        print(f"{2000 / max(time.time() - t, 1e-6):,.0f}")
    except Exception as exc:  # noqa: BLE001
        print("bloom check skipped:", exc)
    return 0


def cmd_dash(a) -> int:
    from . import dashboard

    try:
        dashboard.serve(a.db, a.log, a.host, a.port)
    except KeyboardInterrupt:
        pass
    return 0


def cmd_brain(a) -> int:
    """G11: password -> SHA256 -> key, checked against the same filters."""
    from . import brainwallet
    from .bloom import Bloom
    filters = discover_filters()
    chains, paths = pipeline.resolve_chains("both", filters)
    if not chains:
        print("no filters")
        return 2
    blooms = {n: Bloom.load(p) for n, p in paths.items()}
    st = Store(a.db)
    n = hits = 0
    for pw, src, score in brainwallet.candidates(a.list or []):
        addrs = brainwallet.derive_addresses(pw, chains)
        n += 1
        for name, addr in addrs.items():
            if addr in blooms[name]:
                st.add_hit([0] * 12, pw, name, addr, "brainwallet")
                hits += 1
                print(f"  HIT {name} {addr} <- {pw}")
    print(f"brainwallet: {n:,} passwords, {hits} hits")
    return 0


def cmd_vault(a) -> int:
    from . import vault
    got = None
    if a.wordlist:
        words = [w.strip() for w in open(a.wordlist, encoding="utf-8", errors="ignore")]
        got = vault.crack_dictionary(a.file, words, a.limit)
    if not got:
        got = vault.crack_hashcat(a.file, a.wordlist or "", a.rules)
    print(f"password/seed: {got or 'not found'}")
    if got:
        from . import notify
        notify.send(f"vault cracked: {a.file}\n{got}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="seedhunter", description=__doc__)
    ap.add_argument("--db", default=DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("gen", help="generate candidates")
    g.add_argument("--phrase", action="append", help="a known/leaked 12-word phrase -> mutate + permute")
    g.add_argument("--set", action="append", help="file of known words (order unknown)")
    g.add_argument("--repair", help="file of raw human text / OCR")
    g.add_argument("--breach", action="append", help="password list file")
    g.add_argument("--text", action="append", default=[], help="extra corpus file")
    g.add_argument("--sources", default="quote,scripture,lyrics")
    g.add_argument("--all-text", action="store_true", help="use every corpus file")
    g.add_argument("--patterns", action="store_true")
    g.add_argument("--weak", action="store_true",
                   help="known weak / test-vector / leaked mnemonics")
    g.add_argument("--markov", dest="corpus_markov", action="append")
    g.add_argument("--markov-n", type=int, default=200_000)
    g.add_argument("--llm", action="store_true")
    g.add_argument("--llm-n", type=int, default=200)
    g.add_argument("--mine", action="store_true")
    g.add_argument("--mine-pastes", type=int, default=60)
    g.add_argument("--mut-depth", type=int, default=2)
    g.add_argument("--remix", type=int, default=0, metavar="N",
                   help="N new phrases built from existing seeds (crossover / shuffle / random words)")
    g.add_argument("--remix-pool", action="append", default=[],
                   help="phrase file to remix (default: weak corpus + harvested phrases)")
    g.add_argument("--limit", type=int, default=0, help="max candidates per source")
    g.set_defaults(func=cmd_gen)

    r = sub.add_parser("run", help="run the search")
    r.add_argument("--scope", default="both",
                   choices=["eth", "btc", "both", "multi", "deep", "all",
                            "ltc", "doge", "trx", "xrp", "sol"])
    r.add_argument("--chain", help="comma list of exact filter chains")
    r.add_argument("--workers", type=int, default=2)
    r.add_argument("--seconds", type=int, default=0)
    r.add_argument("--max", type=int, default=0)
    r.add_argument("--quiet", action="store_true")
    r.add_argument("--topup", type=int, default=0,
                   help="generate more candidates if pending drops below N")
    r.add_argument("--auto-verify", type=int, default=0, metavar="N")
    r.add_argument("--shuffle", action="store_true",
                   help="try candidates in random order instead of by source/score")
    r.set_defaults(func=cmd_run)

    e = sub.add_parser("export", help="print the next N candidates as phrases")
    e.add_argument("-n", type=int, default=100)
    e.add_argument("--out")
    e.set_defaults(func=cmd_export)

    cv = sub.add_parser("coverage", help="what this bot can and cannot find")
    cv.set_defaults(func=cmd_coverage)

    v = sub.add_parser("verify", help="verify pending bloom hits")
    v.add_argument("--limit", type=int, default=20)
    v.add_argument("--deep", action="store_true",
                   help="full sweep: passphrases x paths x accounts+addresses (slow)")
    v.set_defaults(func=cmd_verify)

    w = sub.add_parser("watch", help="poll used-but-empty wallets, alert if balance arrives")
    w.add_argument("--interval", type=int, default=600, help="seconds between rounds")
    w.add_argument("--limit", type=int, default=500)
    w.add_argument("--once", action="store_true")
    w.set_defaults(func=cmd_watch)

    ck = sub.add_parser("check", help="paste bot messages -> extract addresses -> balances")
    ck.add_argument("--file", help="text file with the pasted messages")
    ck.add_argument("--text", help="messages as a string")
    ck.add_argument("--pause", type=float, default=0.15)
    ck.set_defaults(func=cmd_check)

    hv = sub.add_parser("harvest", help="text/stealer logs -> BIP39 seeds -> balances")
    hv.add_argument("--file", help="text file (stealer log dump, github dump, paste)")
    hv.add_argument("--text", help="text as a string")
    hv.add_argument("--accounts", default="0", help="account indexes, e.g. 0,1,7")
    hv.add_argument("--chains", help="comma list (default: all 11)")
    hv.add_argument("--include-tests", action="store_true", help="keep spec test vectors")
    hv.add_argument("--no-check", action="store_true", help="extract only, no balances")
    hv.add_argument("--limit", type=int, default=0)
    hv.set_defaults(func=cmd_harvest)

    s = sub.add_parser("stats", help="queue + filter + hit report")
    s.set_defaults(func=cmd_stats)

    i = sub.add_parser("init", help="create the database")
    i.set_defaults(func=cmd_init)

    d = sub.add_parser("doctor", help="environment self-check")
    d.set_defaults(func=cmd_doctor)

    b = sub.add_parser("brain", help="brainwallet scan (password -> sha256 -> key)")
    b.add_argument("--list", action="append", help="password list file")
    b.set_defaults(func=cmd_brain)

    ds = sub.add_parser("dash", help="web dashboard for a running hunt")
    ds.add_argument("--db", default=os.environ.get("SEEDHUNTER_DB", "runtime/remote.db"))
    ds.add_argument("--log", default=os.environ.get("SEEDHUNTER_LOG", "runtime/run.log"))
    ds.add_argument("--host", default="127.0.0.1")
    ds.add_argument("--port", type=int, default=8000)
    ds.set_defaults(func=cmd_dash)

    w = sub.add_parser("vault", help="wallet vault / keystore password recovery")
    w.add_argument("file")
    w.add_argument("--wordlist")
    w.add_argument("--rules")
    w.add_argument("--limit", type=int, default=2_000_000)
    w.set_defaults(func=cmd_vault)

    pr = sub.add_parser("prune", help="drop old finished rows (hits are kept)")
    pr.add_argument("--keep", type=int, default=2000000)
    pr.set_defaults(func=cmd_prune)

    n = sub.add_parser("notify", help="test / configure the Telegram & Discord channels")
    n.add_argument("--text")
    n.add_argument("--token", help="telegram bot token or discord bot token for discovery")
    n.add_argument("--chat", help="telegram chat id (with --token: saves both to data/notify.json)")
    n.add_argument("--find-chat", action="store_true", help="read Telegram getUpdates and save chat_id")
    n.add_argument("--discord-scan", action="store_true", help="find the bot's first text channel")
    n.set_defaults(func=cmd_notify)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
