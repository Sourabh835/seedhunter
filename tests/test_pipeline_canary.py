"""Canary test: does the whole pipeline actually FIND a known phrase?

We build a tiny bloom filter from addresses whose phrases we know, drop the
phrases into the queue, run the worker, and require the hits back. A silent
bug in derivation/checksum/bloom would make a long run worthless, so this runs
before every deployment.
"""
import os
import sys

BASE_D = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE_D, "src"))

from seedhunter import core, pipeline
from seedhunter.bloom import Bloom
from seedhunter.store import Store

DB = os.path.join(BASE_D, "runtime", "canary.db")
FILT = os.path.join(BASE_D, "data", "filters", "canary.npy")
FILT_BTC = os.path.join(BASE_D, "data", "filters", "canary_btc.npy")
FILT_ETH = os.path.join(BASE_D, "data", "filters", "canary_eth.npy")

PHRASES = [
    "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about",
    "legal winner thank year wave sausage worth useful legal winner thank yellow",
    "zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo wrong",
]


def main() -> int:
    chains = core.chain_set("both")
    for f in (DB, DB + "-wal", DB + "-shm", FILT, FILT + ".json",
              FILT_BTC, FILT_BTC + ".json", FILT_ETH, FILT_ETH + ".json"):
        if os.path.exists(f):
            os.remove(f)

    b = Bloom.sized_for(len(PHRASES) * len(chains) + 100, 1e-9)
    for ph in PHRASES:
        for name, addr in core.phrase_addresses(ph, chains).items():
            b.add(addr)
    b.add("1BoatSLRHtKNngkdXEeobR76b53LETtpyT")  # decoy, must not hit
    b.save(FILT_BTC, {"chain": "btc", "source": "test"})
    b.save(FILT_ETH, {"chain": "eth", "source": "test"})
    print(f"filter: {b.count} addresses from {len(PHRASES)} phrases")

    st = Store(DB)
    for ph in PHRASES:
        st.add_many([(tuple(core.surface_map()[w] for w in ph.split()), "canary", 1.0)])
    st.add_many([((i,) * 12, "canary-noise", 0.1) for i in range(200, 260)])
    print(f"queue: {st.counts()['total']} candidates")

    filters = {"eth": FILT_ETH, "btc": FILT_BTC}
    out = pipeline.run(DB, filters, scope="both", workers=1, quiet=True)
    print("run:", out)

    st2 = Store(DB)
    hits = st2.all_hits()
    found = {h[0] for h in hits}
    print(f"hits: {len(hits)}")
    ok = True
    for ph in PHRASES:
        got = ph in found
        ok &= got
        print(("  PASS " if got else "  FAIL ") + "found " + ph[:28] + "...")
    print(f"  stray hits: {len([h for h in hits if h[0] not in PHRASES])}")
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
