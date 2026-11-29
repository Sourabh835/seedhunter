"""Correctness gate. Run BEFORE any long job: `python tests/test_core.py`"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from seedhunter import core

FAILS = []


def check(name, got, want):
    ok = got == want
    print(("  PASS " if ok else "  FAIL ") + name)
    if not ok:
        print(f"        got  {got}\n        want {want}")
        FAILS.append(name)


print("[1] BIP39 official test vectors")
v1 = "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"
idxs = [core.surface_map()[w] for w in v1.split()]
check("checksum valid (vector 1)", core.checksum_ok(idxs), True)
check("entropy roundtrip all-zero", core.mnemonic_from_entropy(bytes(16)), v1)
e = bytes.fromhex("7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f7f")
v2 = core.mnemonic_from_entropy(e)
check("vector 2 (7f*16)", v2,
      "legal winner thank year wave sausage worth useful legal winner thank yellow")
check("vector 2 checksum", core.checksum_ok([core.surface_map()[w] for w in v2.split()]), True)
check("invalid checksum rejected",
      core.checksum_ok(idxs[:-1] + [(idxs[-1] + 1) % 2048]), False)
check("repair_last_word recovers 'about'",
      core.wordlist()[core.repair_last_word(idxs[:-1])], "about")

print("[2] word repair (human spelling -> wordlist)")
for raw, want in [("ABANDON", "abandon"), ("aband", "abandon"), ("colours", "color"),
                  ("acheive", "achieve"), ("wallets", "wall"), ("zebr", "zebra")]:
    w = core.normalise_word(raw)
    check(f"repair {raw!r}", core.wordlist()[w] if w is not None else None, want)

print("[3] cross-check vs bip_utils (independent implementation)")
from bip_utils import (Bip39SeedGenerator, Bip44, Bip44Coins, Bip49, Bip49Coins,
                       Bip84, Bip84Coins, Bip86, Bip86Coins, Bip44Changes)

PHRASES = [
    "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about",
    "legal winner thank year wave sausage worth useful legal winner thank yellow",
    "zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo wrong",
]
chains = core.chain_set("multi") + [core.Chain("btc44", "p2pkh", core.PATHS["btc"][1]),
                                    core.Chain("btc49", "p2sh", core.PATHS["btc"][2], "bc", 5)]
by_name = {c.name: c for c in chains}
for ph in PHRASES:
    seed = Bip39SeedGenerator(ph).Generate()
    check(f"seed matches bip_utils ({ph.split()[0]}..)",
          core.to_seed(ph), seed)
    eth_want = Bip44.FromSeed(seed, Bip44Coins.ETHEREUM).Purpose().Coin().Account(0) \
        .Change(Bip44Changes.CHAIN_EXT).AddressIndex(0).PublicKey().ToAddress()
    check(f"eth addr ({ph.split()[0]}..)", core.phrase_addresses(ph, [by_name["eth"]])["eth"], eth_want)
    b84 = Bip84.FromSeed(seed, Bip84Coins.BITCOIN).Purpose().Coin().Account(0) \
        .Change(Bip44Changes.CHAIN_EXT).AddressIndex(0).PublicKey().ToAddress()
    check(f"btc84 addr ({ph.split()[0]}..)", core.phrase_addresses(ph, [by_name["btc84"]])["btc84"], b84)
    b44 = Bip44.FromSeed(seed, Bip44Coins.BITCOIN).Purpose().Coin().Account(0) \
        .Change(Bip44Changes.CHAIN_EXT).AddressIndex(0).PublicKey().ToAddress()
    check(f"btc44 addr ({ph.split()[0]}..)", core.phrase_addresses(ph, [by_name["btc44"]])["btc44"], b44)
    b49 = Bip49.FromSeed(seed, Bip49Coins.BITCOIN).Purpose().Coin().Account(0) \
        .Change(Bip44Changes.CHAIN_EXT).AddressIndex(0).PublicKey().ToAddress()
    check(f"btc49 addr ({ph.split()[0]}..)", core.phrase_addresses(ph, [by_name["btc49"]])["btc49"], b49)

print("[4] benchmark (hot loop, single core)")
phrase = v1
t0 = time.perf_counter()
N = 200
eth_chain = [by_name["eth"]]
for _ in range(N):
    seed = core.to_seed(phrase)
    eth_chain[0].address(core.derive_priv(seed, core.PATHS["eth"][0]))
dt = time.perf_counter() - t0
print(f"  eth-path full pipeline: {N/dt:.0f} seeds/s")
t0 = time.perf_counter()
for _ in range(N):
    core.to_seed(phrase)
dt2 = time.perf_counter() - t0
print(f"  pbkdf2 alone:           {N/dt2:.0f} seeds/s  ({dt2/dt*100:.0f}% of pipeline)")
t0 = time.perf_counter()
for _ in range(N * 10):
    core.checksum_ok(idxs)
print(f"  checksum filter:        {N*10/(time.perf_counter()-t0):.0f}/s")

print()
if FAILS:
    print(f"RESULT: {len(FAILS)} FAILED -> {FAILS}")
    sys.exit(1)
print("RESULT: ALL PASS")
