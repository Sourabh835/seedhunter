"""seedhunter.verify — authoritative check of a bloom hit.

A bloom hit is a candidate, not a finding. Rules here, all tested by
tests/test_no_false_negatives.py:

1. Re-derive from the PHRASE, never trust the address that hit the filter.
2. Sweep the full matrix: BIP39 passphrase candidates x account 0..N x
   address index 0..N x every derivation path we believe people use.
3. Two independent APIs for BTC; Blockchair for ETH **including ERC-20**,
   because a 0-ETH address can still hold a large token balance.
4. Never report "empty" from one failed request — retry before concluding.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from . import core
from .store import Store

UA = {"User-Agent": "seedhunter/1.0"}
PASS_PHRASES = ["", "1234", "password", "12345678", "123456"]

# chain -> (address kind, path template, hrp, base58 version)
MATRIX = {
    "eth":   ("eth",    "m/44'/60'/{a}'/0/{i}", "bc", 0),
    "btc84": ("p2wpkh", "m/84'/0'/{a}'/0/{i}",  "bc", 0),
    "btc44": ("p2pkh",  "m/44'/0'/{a}'/0/{i}",  "bc", 0),
    "btc49": ("p2sh",   "m/49'/0'/{a}'/0/{i}",  "bc", 5),
    "ltc84": ("p2wpkh", "m/84'/2'/{a}'/0/{i}",  "ltc", 0),
    "doge":  ("p2pkh",  "m/44'/3'/{a}'/0/{i}",  "doge", 30),
}


def _get(url: str, timeout: int = 25, retries: int = 3):
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as exc:
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise last  # type: ignore[misc]


def _btc_net(addr: str) -> int | None:
    """sats on chain, from two independent explorers; None if both fail."""
    for url, key in ((f"https://mempool.space/api/address/{addr}", "chain_stats"),
                     (f"https://blockstream.info/api/address/{addr}", "chain_stats")):
        try:
            d = _get(url, retries=2)
            cs = d.get(key, {})
            return int(cs.get("funded_txo_sum", 0)) - int(cs.get("spent_txo_sum", 0))
        except Exception:
            continue
    return None


def _eth_net(addr: str) -> tuple[int | None, list]:
    try:
        d = _get(f"https://api.blockchair.com/ethereum/dashboards/address/{addr}?erc_20=true")
        node = d["data"][addr.lower()]
        return int(node["address"]["balance"]), node.get("erc_20") or []
    except Exception:
        return None, []


def lookup_default(name: str, addr: str) -> tuple[int | None, list]:
    if name == "eth":
        return _eth_net(addr)
    if name in ("btc84", "btc44", "btc49"):
        return _btc_net(addr), []
    return None, []


def check_phrase(phrase: str, chains: list[str] | None = None, passphrases=PASS_PHRASES,
                 accounts: int = 4, addresses: int = 4, pause: float = 0.32,
                 lookup=None) -> list[dict]:
    """Full sweep for one phrase. Returns every funded address found.

    `lookup(chain_name, address) -> (balance, tokens)` is injectable so the sweep
    logic is testable without network access.
    """
    lookup = lookup or lookup_default
    chains = chains or list(MATRIX)
    found: list[dict] = []
    for pp in passphrases:
        seed = core.to_seed(phrase, pp)
        for name in chains:
            kind, tmpl, hrp, ver = MATRIX[name]
            ch = core.Chain(name, kind, core.Path("m/0'"), hrp, ver)
            for a in range(accounts):
                for i in range(addresses):
                    ch.path = core.Path(tmpl.format(a=a, i=i))
                    addr = ch.address(core.derive_priv(seed, ch.path))
                    bal, toks = lookup(name, addr)
                    if pause:
                        time.sleep(pause)
                    if bal:
                        found.append({"chain": name, "addr": addr, "bal": str(bal),
                                      "tokens": json.dumps(toks[:10]), "path": ch.path.raw,
                                      "passphrase": pp})
        if found:
            break  # a passphrase hit is enough; other passphrases only if empty
    return found


def verify_pending(db_path: str, limit: int = 20, notify=None) -> int:
    st = Store(db_path)
    rows = st.pending_hits()[:limit]
    confirmed = 0
    for hid, phrase, chain, addr, _source in rows:
        # the filter chain narrows the sweep but never limits it: a phrase found
        # via btc84 still gets the eth/49'/44' check, because the wallet the user
        # actually used may be on another path.
        hits = check_phrase(phrase)
        if hits:
            first = hits[0]
            st.db.execute("UPDATE hits SET balance=?, tokens=? WHERE id=?",
                          (first["bal"], first["tokens"], hid))
            msg = (f"LIVE WALLET\n{phrase}\n{first['chain']} {first['addr']}\n"
                   f"balance={first['bal']} tokens={first['tokens'][:120]}\n"
                   f"path={first['path']}")
            print("  " + msg.replace("\n", " | "))
            if notify:
                notify.send(msg)
            confirmed += 1
        else:
            st.db.execute("UPDATE hits SET balance='0' WHERE id=?", (hid,))
    return confirmed
