"""Address-derivation vectors for every supported chain.

Reference values were produced independently by bip_utils 2.14.1 (BIP44/49/84)
and for Solana by SLIP-0010 m/44'/501'/0'/0' (Phantom path). A derivation or
encoding bug here would make a real hit invisible, so this runs in CI-ish
fashion before deployments:

    python tests/test_chains.py
"""
import os
import sys

BASE_D = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE_D, "src"))

from seedhunter import core  # noqa: E402

MNEMONIC = " ".join(["abandon"] * 11 + ["about"])

REF = {
    "btc84": "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu",
    "btc44": "1LqBGSKuX5yYUonjxT5qGfpUsXKYYWeabA",
    "btc49": "37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf",
    "ltc84": "ltc1qjmxnz78nmc8nq77wuxh25n2es7rzm5c2rkk4wh",
    "ltc44": "LUWPbpM43E2p7ZSh8cyTBEkvpHmr3cB8Ez",
    "ltc49": "M7wtsL7wSHDBJVMWWhtQfTMSYYkyooAAXM",
    "doge": "DBus3bamQjgJULBJtYXpEzDWQRwF5iwxgC",
    "trx": "TUEZSdKsoDHQMeZwihtdoBiN46zxhGWYdH",
    "xrp": "rHsMGQEkVNJmpGWs8XUBoTBiAAbwxZN5v3",
    "sol": "HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk",
    "sol_legacy": "GjJyeC1r2RgkuoCWMyPYkCWSGSGLcz266EaAkLA27AhL",
    "sol_acc1": "Hh8QwFUA6MtVu1qAoq12ucvFHNwCcVTV7hpWjeY1Hztb",
    "eth": "0x9858EfFD232B4033E47d90003D41EC34EcaEda94",
    # BNB Smart Chain uses the Ethereum derivation + address for the same seed.
}


def main() -> int:
    seed = core.to_seed(MNEMONIC)
    chains = {c.name: c for c in core.chain_set("all")}
    bad = 0
    for name, want in REF.items():
        got = chains[name].address(chains[name].priv(seed))
        ok = got == want
        bad += not ok
        print(("PASS " if ok else "FAIL ") + f"{name:6s} {got}" + ("" if ok else f"  want {want}"))
    # pure-python ed25519 fallback must give the same address as PyNaCl
    saved = core._nacl_seed_keypair
    core._nacl_seed_keypair = None
    try:
        got = chains["sol"].address(chains["sol"].priv(seed))
        print(("PASS " if got == REF["sol"] else "FAIL ") + "sol(pure-python ed25519)")
        bad += got != REF["sol"]
    finally:
        core._nacl_seed_keypair = saved
    print("RESULT:", "PASS" if not bad else f"FAIL ({bad})")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
