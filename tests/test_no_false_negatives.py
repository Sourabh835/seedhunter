"""No-false-negative test: a VALID phrase must never be reported as invalid.

This is the test the user actually cares about. It plants phrases whose wallet
lives on EACH derivation path, runs the real worker, and requires every one of
them back. If a phrase is valid but the path/passphrase/checksum logic misses
it, this fails and no long run should be started.
"""
import os
import sys

BASE_D = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE_D, "src"))

from seedhunter import core, pipeline, verify
from seedhunter.bloom import Bloom
from seedhunter.store import Store

DB = os.path.join(BASE_D, "runtime", "nofn.db")
FILT = os.path.join(BASE_D, "data", "filters", "nofn.npy")
N = 6


def main() -> int:
    for f in (DB, DB + "-wal", DB + "-shm", FILT, FILT + ".json"):
        if os.path.exists(f):
            os.remove(f)

    # one phrase per derivation path, plus one with a BIP39 passphrase
    paths = [("eth", "m/44'/60'/0'/0/0"), ("btc84", "m/84'/0'/0'/0/0"),
             ("btc44", "m/44'/0'/0'/0/0"), ("btc49", "m/49'/0'/0'/0/0")]
    planted = []
    for i in range(N):
        ph = core.generate_mnemonic()
        planted.append((ph, paths[i % len(paths)]))
    pp_phrase = core.generate_mnemonic()
    planted.append((pp_phrase, ("eth", "m/44'/60'/0'/0/0")))
    passphrase = "1234"

    b = Bloom.sized_for(1000, 1e-9)
    expect = {}
    for ph, (name, raw) in planted:
        kind = {"eth": "eth", "btc84": "p2wpkh", "btc44": "p2pkh", "btc49": "p2sh"}[name]
        ver = 5 if name == "btc49" else 0
        ch = core.Chain(name, kind, core.Path(raw), "bc", ver)
        addr = ch.address(core.derive_priv(core.to_seed(ph, ""), ch.path))
        b.add(addr)
        expect[ph] = (name, addr, raw, "")
    # the 25th-word wallet: plant BOTH the plain and the passphrase address, so the
    # worker finds the phrase and verify() must then find the funded (4th-word) one
    kind = "eth"
    ch = core.Chain("eth", "eth", core.Path("m/44'/60'/0'/0/0"))
    for pp in ("", passphrase):
        b.add(ch.address(core.derive_priv(core.to_seed(pp_phrase, pp), ch.path)))
    expect[pp_phrase] = ("eth", ch.address(core.derive_priv(core.to_seed(pp_phrase, passphrase), ch.path)),
                         "m/44'/60'/0'/0/0", passphrase)
    b.save(FILT, {"chain": "btc", "source": "nofn"})
    print(f"planted {len(expect)} phrases across 4 paths (+1 with passphrase)")

    st = Store(DB)
    st.add_many([(tuple(core.surface_map()[w] for w in ph.split()), "plant", 1.0) for ph, _ in planted])
    st.add_many([((i,) * 12, "noise", 0.1) for i in range(300, 360)])

    # deep scope = eth + all three BTC paths, so no path can be missed
    out = pipeline.run(DB, {"btc": FILT, "eth": FILT}, "deep", workers=1, quiet=True)
    print("run:", out)

    found = {h[0]: h for h in Store(DB).all_hits()}
    ok = True
    for ph, (name, addr, raw, pp) in expect.items():
        got = ph in found
        ok &= got
        tag = f"passphrase={pp!r}" if pp else ""
        print(("  PASS " if got else "  FAIL ") + f"{name:6} {raw:22} {tag} {ph[:24]}...")

    # verify() must find the passphrase-funded address, offline via injected lookup
    target = expect[pp_phrase][1]

    def fake(name, addr):
        return (12345, []) if addr == target else (0, [])

    hits = verify.check_phrase(pp_phrase, chains=["eth"], accounts=1, addresses=1, pause=0, lookup=fake)
    got_pp = bool(hits) and hits[0]["passphrase"] == passphrase
    ok &= got_pp
    print(("  PASS " if got_pp else "  FAIL ") + "verify() recovers the 25th-word wallet")

    strays = len([h for h in found if h not in expect])
    print(f"  stray hits: {strays}")
    ok &= strays == 0
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
