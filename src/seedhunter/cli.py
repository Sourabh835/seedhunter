"""seedhunter.cli — command line entry point."""
from __future__ import annotations

import argparse
import glob
import json
import os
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
            continue
        count = int(meta.get("count") or 0)
        if chain not in best or count > best[chain][0]:
            best[chain] = (count, p)
    return {k: v[1] for k, v in best.items()}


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
    files = corpus()
    if not files:
        return 0
    seed = seed if seed is not None else int(time.strftime("%Y%m%d%H"))
    added = 0
    for _ in range(20):
        added += st.add_many(G.markov(files, n=markov_n, seed=seed + added))
        if st.counts()["pending"] >= target:
            break
    return added


# ------------------------------------------------------------------- run

def cmd_run(a) -> int:
    filters = discover_filters()
    if not filters:
        print("no filters in data/filters — run scripts/build_btc_filter.sh first")
        return 2
    if a.chain:
        want = set(a.chain.split(","))
        filters = {k: v for k, v in filters.items() if k in want}
    st = Store(a.db)
    if a.topup:
        n = topup(st, a.topup)
        if n:
            print(f"topped up +{n:,} candidates")
    out = pipeline.run(a.db, filters, a.scope, a.workers, a.seconds, a.max, a.quiet)
    if a.auto_verify and out["hits"]:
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
    n = verify.verify_pending(a.db, limit=a.limit, notify=notify)
    print(f"confirmed live: {n}")
    return 0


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
    print("wordlists:", {k: len(core.wordlist(k)) for k in core.WORDLIST_FILES})
    print("filters:", discover_filters())
    print("corpus files:", corpus())
    print("db:", a.db, "exists" if os.path.exists(a.db) else "MISSING")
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
    g.add_argument("--markov", dest="corpus_markov", action="append")
    g.add_argument("--markov-n", type=int, default=200_000)
    g.add_argument("--llm", action="store_true")
    g.add_argument("--llm-n", type=int, default=200)
    g.add_argument("--mine", action="store_true")
    g.add_argument("--mine-pastes", type=int, default=60)
    g.add_argument("--mut-depth", type=int, default=2)
    g.add_argument("--limit", type=int, default=0, help="max candidates per source")
    g.set_defaults(func=cmd_gen)

    r = sub.add_parser("run", help="run the search")
    r.add_argument("--scope", default="both", choices=["eth", "btc", "both", "multi", "deep"])
    r.add_argument("--chain", help="comma list of exact filter chains")
    r.add_argument("--workers", type=int, default=2)
    r.add_argument("--seconds", type=int, default=0)
    r.add_argument("--max", type=int, default=0)
    r.add_argument("--quiet", action="store_true")
    r.add_argument("--topup", type=int, default=0,
                   help="generate more candidates if pending drops below N")
    r.add_argument("--auto-verify", type=int, default=0, metavar="N")
    r.set_defaults(func=cmd_run)

    e = sub.add_parser("export", help="print the next N candidates as phrases")
    e.add_argument("-n", type=int, default=100)
    e.add_argument("--out")
    e.set_defaults(func=cmd_export)

    cv = sub.add_parser("coverage", help="what this bot can and cannot find")
    cv.set_defaults(func=cmd_coverage)

    v = sub.add_parser("verify", help="verify pending bloom hits")
    v.add_argument("--limit", type=int, default=20)
    v.set_defaults(func=cmd_verify)

    s = sub.add_parser("stats", help="queue + filter + hit report")
    s.set_defaults(func=cmd_stats)

    i = sub.add_parser("init", help="create the database")
    i.set_defaults(func=cmd_init)

    d = sub.add_parser("doctor", help="environment self-check")
    d.set_defaults(func=cmd_doctor)

    b = sub.add_parser("brain", help="brainwallet scan (password -> sha256 -> key)")
    b.add_argument("--list", action="append", help="password list file")
    b.set_defaults(func=cmd_brain)

    w = sub.add_parser("vault", help="wallet vault / keystore password recovery")
    w.add_argument("file")
    w.add_argument("--wordlist")
    w.add_argument("--rules")
    w.add_argument("--limit", type=int, default=2_000_000)
    w.set_defaults(func=cmd_vault)

    n = sub.add_parser("notify", help="test / configure the Telegram & Discord channels")
    n.add_argument("--text")
    n.add_argument("--token", help="telegram bot token or discord bot token for discovery")
    n.add_argument("--find-chat", action="store_true", help="read Telegram getUpdates and save chat_id")
    n.add_argument("--discord-scan", action="store_true", help="find the bot's first text channel")
    n.set_defaults(func=cmd_notify)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
