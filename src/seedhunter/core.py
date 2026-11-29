"""
seedhunter.core — BIP39 / BIP32 / address primitives.

Design goals: fast enough for a hot brute-force loop, zero fragile deps,
and verifiable against official test vectors.

Deps: hashlib (stdlib), coincurve (libsecp256k1), pycryptodome (keccak/ripemd160).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import struct
from functools import lru_cache
from typing import Iterable, Sequence

import coincurve
from Crypto.Hash import RIPEMD160 as _RIPEMD160
from Crypto.Hash import keccak as _keccak

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(BASE, "data")

# ---------------------------------------------------------------- wordlists

WORDLIST_FILES = {
    "bip39": "wordlist_bip39_en.txt",
    "electrum_v1": "wordlist_electrum_v1.txt",
    "monero": "wordlist_monero_legacy.txt",
    "slip39": "wordlist_slip39.txt",
}


@lru_cache(maxsize=None)
def wordlist(name: str = "bip39") -> tuple[str, ...]:
    path = os.path.join(DATA, WORDLIST_FILES[name])
    with open(path, encoding="utf-8") as fh:
        words = [w.strip() for w in fh if w.strip()]
    return tuple(words)


@lru_cache(maxsize=None)
def _index(name: str = "bip39") -> dict[str, int]:
    return {w: i for i, w in enumerate(wordlist(name))}


@lru_cache(maxsize=None)
def _prefix(name: str = "bip39") -> dict[str, int]:
    """BIP39 guarantees unique 4-letter prefixes -> free typo/abbrev repair."""
    out: dict[str, int] = {}
    for i, w in enumerate(wordlist(name)):
        out.setdefault(w[:4], i)
    return out


def normalise_word(raw: str, name: str = "bip39", fuzzy: bool = True) -> int | None:
    """Map any human spelling to a wordlist index: exact -> prefix -> fuzzy.

    Handles: case, punctuation, plurals, -ing/-ed, British/US spellings,
    common typos (1 edit), and 4-letter abbreviations that real wallets accept.
    fuzzy=False skips the edit-distance pass (10-50x faster on huge corpora).
    """
    w = "".join(ch for ch in raw.lower().strip() if ch.isalpha())
    if not w:
        return None
    idx = _index(name)
    if w in idx:
        return idx[w]
    pre = _prefix(name)
    if len(w) >= 4 and w[:4] in pre:
        return pre[w[:4]]
    if len(w) < 3:
        return None
    # morphological variants
    for cand in (w[:-1], w[:-2], w[:-3], w + "e", w + "s", w + "y", w[:-1] + "y"):
        if cand in idx:
            return idx[cand]
    if not fuzzy:
        return None
    # typo tolerance: edit distance only inside cheap prefix buckets (not 2048 x lev)
    best, best_d = None, 3
    for plen in (3, 2):
        if len(w) <= plen:
            continue
        bucket = _PREFIX3.get(w[:plen]) if plen == 3 else _PREFIX2.get(w[:2])
        for i in bucket or ():
            word = WL[i]
            if abs(len(word) - len(w)) > 2:
                continue
            d = _lev(word, w)
            if d < best_d:
                best, best_d = i, d
                if d == 1:
                    return best
        if best is not None:
            return best
    return best


def _lev(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def surface_map(name: str = "bip39") -> dict[str, int]:
    """word -> index for exact lookups in hot loops."""
    return dict(_index(name))


# module-level caches used by normalise_word (built once, ~2048 entries)
WL: tuple[str, ...] = wordlist("bip39")
_PREFIX3: dict[str, list[int]] = {}
_PREFIX2: dict[str, list[int]] = {}
for _i, _w in enumerate(WL):
    _PREFIX3.setdefault(_w[:3], []).append(_i)
    _PREFIX2.setdefault(_w[:2], []).append(_i)


# ------------------------------------------------------------------- BIP39

def indices_to_bits(idxs: Sequence[int]) -> tuple[int, int, int]:
    """Return (value, entropy_bits, checksum_bits) for a candidate index list."""
    n = len(idxs) * 11
    v = 0
    for i in idxs:
        v = (v << 11) | i
    ent_bits = n * 32 // 33
    return v, ent_bits, n - ent_bits


VALID_LENGTHS = (12, 15, 18, 21, 24)


def checksum_ok(idxs: Sequence[int]) -> bool:
    if len(idxs) not in VALID_LENGTHS:
        return False
    v, ent_bits, cs_bits = indices_to_bits(idxs)
    ent = v >> cs_bits
    want = v & ((1 << cs_bits) - 1)
    digest = hashlib.sha256(ent.to_bytes(ent_bits // 8, "big")).digest()
    return (digest[0] >> (8 - cs_bits)) == want


def entropy_to_indices(entropy: bytes) -> list[int]:
    ent_bits = len(entropy) * 8
    cs_bits = ent_bits // 32
    digest = hashlib.sha256(entropy).digest()
    v = (int.from_bytes(entropy, "big") << cs_bits) | (digest[0] >> (8 - cs_bits))
    total = (ent_bits + cs_bits) // 11
    return [(v >> (11 * (total - 1 - i))) & 0x7FF for i in range(total)]


def mnemonic_from_entropy(entropy: bytes, name: str = "bip39") -> str:
    wl = wordlist(name)
    return " ".join(wl[i] for i in entropy_to_indices(entropy))


def generate_mnemonic(strength: int = 128, name: str = "bip39") -> str:
    return mnemonic_from_entropy(os.urandom(strength // 8), name)


def to_seed(mnemonic: str, passphrase: str = "") -> bytes:
    """BIP39 seed: PBKDF2-HMAC-SHA512, 2048 rounds. THE hot operation."""
    return hashlib.pbkdf2_hmac(
        "sha512",
        " ".join(mnemonic.strip().split()).encode("utf-8"),
        ("mnemonic" + passphrase).encode("utf-8"),
        2048,
        64,
    )


def valid_last_words(idxs: Sequence[int], name: str = "bip39") -> list[int]:
    """All word indices that make a valid phrase as the final word.

    11 words = 121 known bits of a 132-bit string -> 7 entropy bits unknown ->
    2^7 = 128 entropies, each with its own valid checksum -> 128 candidates.
    (128, not 1: the checksum constrains, it does not determine.)
    """
    total = len(idxs) + 1
    if total not in VALID_LENGTHS:
        return []
    ent_bits = total * 11 * 32 // 33
    cs_bits = total * 11 - ent_bits
    known = len(idxs) * 11
    rem = ent_bits - known
    v = 0
    for i in idxs:
        v = (v << 11) | i
    out = []
    for low in range(1 << rem):
        ent = (v << rem) | low
        d = hashlib.sha256(ent.to_bytes(ent_bits // 8, "big")).digest()
        cs = d[0] >> (8 - cs_bits)
        out.append((low << cs_bits) | cs)
    return out


def repair_last_word(idxs: Sequence[int], name: str = "bip39") -> int:
    """One canonical completion. Every value of the unknown bits yields a valid
    word, so the first (low=0) is free: a single SHA256, not 2048."""
    total = len(idxs) + 1
    if total not in VALID_LENGTHS:
        return 0
    ent_bits = total * 11 * 32 // 33
    cs_bits = total * 11 - ent_bits
    rem = ent_bits - len(idxs) * 11
    v = 0
    for i in idxs:
        v = (v << 11) | i
    d = hashlib.sha256((v << rem).to_bytes(ent_bits // 8, "big")).digest()
    return d[0] >> (8 - cs_bits)


# ------------------------------------------------------------------- BIP32

HARDENED = 0x80000000


class Path:
    __slots__ = ("raw", "steps", "label")

    def __init__(self, raw: str):
        self.raw = raw
        steps = []
        for part in raw.strip().split("/")[1:]:
            if not part:
                continue
            hard = part.endswith("'") or part.endswith("h")
            steps.append((int(part.rstrip("'hH")), hard))
        self.steps = tuple(steps)
        self.label = raw


# Common paths. Order matters: cheap/high-probability first.
PATHS = {
    "eth": [Path("m/44'/60'/0'/0/0")],
    "btc": [Path("m/84'/0'/0'/0/0"), Path("m/44'/0'/0'/0/0"), Path("m/49'/0'/0'/0/0")],
    "ltc": [Path("m/84'/2'/0'/0/0"), Path("m/44'/2'/0'/0/0")],
    "doge": [Path("m/44'/3'/0'/0/0")],
    "trx": [Path("m/44'/195'/0'/0/0")],
}


def master_key(seed: bytes) -> tuple[bytes, bytes]:
    i = hmac.new(b"Bitcoin seed", seed, hashlib.sha512).digest()
    return i[:32], i[32:]


N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def _ckd_priv(k: bytes, c: bytes, index: int, hardened: bool) -> tuple[bytes, bytes]:
    if hardened:
        data = b"\x00" + k + struct.pack(">I", index | HARDENED)
    else:
        pub = coincurve.PublicKey.from_valid_secret(k).format(compressed=True)
        data = pub + struct.pack(">I", index)
    i = hmac.new(c, data, hashlib.sha512).digest()
    il = int.from_bytes(i[:32], "big")
    child = (il + int.from_bytes(k, "big")) % N
    return child.to_bytes(32, "big"), i[32:]


def derive_priv(seed: bytes, path: Path) -> bytes:
    k, c = master_key(seed)
    for index, hard in path.steps:
        k, c = _ckd_priv(k, c, index, hard)
    return k


# ---------------------------------------------------------------- addresses

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58check(payload: bytes) -> str:
    chk = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    raw = payload + chk
    n = int.from_bytes(raw, "big")
    out = []
    while n:
        n, r = divmod(n, 58)
        out.append(B58[r])
    pad = len(raw) - len(raw.lstrip(b"\x00"))
    return "1" * pad + "".join(reversed(out))


def hash160(data: bytes) -> bytes:
    return _RIPEMD160.new(hashlib.sha256(data).digest()).digest()


def p2pkh(pub_c: bytes, version: int = 0) -> str:
    return b58check(bytes([version]) + hash160(pub_c))


def p2sh_p2wpkh(pub_c: bytes, version: int = 5) -> str:
    redeem = b"\x00\x14" + hash160(pub_c)
    return b58check(bytes([version]) + hash160(redeem))


BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(values: Iterable[int]) -> int:
    gen = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    chk = 1
    for v in values:
        top = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ v
        for i in range(5):
            if (top >> i) & 1:
                chk ^= gen[i]
    return chk


def _hrp_expand(hrp: str) -> list[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convertbits(data: bytes, frombits: int, tobits: int, pad: bool = True) -> list[int]:
    acc = bits = 0
    out = []
    maxv = (1 << tobits) - 1
    for value in data:
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            out.append((acc >> bits) & maxv)
    if pad and bits:
        out.append((acc << (tobits - bits)) & maxv)
    return out


def segwit_addr(hrp: str, witver: int, program: bytes, bech32m: bool = False) -> str:
    const = 0x2BC830A3 if bech32m else 1
    data = [witver] + _convertbits(program, 8, 5)
    pm = _polymod(_hrp_expand(hrp) + data + [0] * 6) ^ const
    chk = [(pm >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(BECH32[d] for d in data + chk)


def p2wpkh(pub_c: bytes, hrp: str = "bc") -> str:
    return segwit_addr(hrp, 0, hash160(pub_c))


def _tagged_hash(tag: str, msg: bytes) -> bytes:
    t = hashlib.sha256(tag.encode()).digest()
    return hashlib.sha256(t + t + msg).digest()


def p2tr(pub_c: bytes, hrp: str = "bc") -> str:
    """BIP86-style key-path-only taproot address."""
    xonly = pub_c[1:]
    t = int.from_bytes(_tagged_hash("TapTweak", xonly), "big")
    tpoint = coincurve.PublicKey.from_valid_secret(
        t.to_bytes(32, "big") if t else b"\x00" * 31 + b"\x01")
    q = coincurve.PublicKey.combine_keys([coincurve.PublicKey(xonly), tpoint])
    return segwit_addr(hrp, 1, q.format(compressed=True)[1:], bech32m=True)


def eth_address(pub_uncompressed: bytes) -> str:
    k = _keccak.new(digest_bits=256)
    k.update(pub_uncompressed[1:])
    return eip55("0x" + k.hexdigest()[-40:])


def eip55(addr: str) -> str:
    """EIP-55 mixed-case checksum, same form bip_utils/etherscan display."""
    a = addr[2:].lower()
    dig = _keccak.new(digest_bits=256)
    dig.update(a.encode())
    h = dig.hexdigest()
    return "0x" + "".join(c.upper() if int(h[i], 16) > 7 else c for i, c in enumerate(a))


# ------------------------------------------------------------- hot pipeline

class Chain:
    """One derivable target family; keeps the per-candidate work minimal."""

    def __init__(self, name: str, kind: str, path: Path, hrp: str = "bc", version: int = 0):
        self.name, self.kind, self.path = name, kind, path
        self.hrp, self.version = hrp, version

    def address(self, priv: bytes) -> str:
        if self.kind == "eth":
            pub = coincurve.PublicKey.from_valid_secret(priv).format(compressed=False)
            return eth_address(pub)
        pub = coincurve.PublicKey.from_valid_secret(priv).format(compressed=True)
        if self.kind == "p2wpkh":
            return p2wpkh(pub, self.hrp)
        if self.kind == "p2tr":
            return p2tr(pub, self.hrp)
        if self.kind == "p2sh":
            return p2sh_p2wpkh(pub, self.version)
        return p2pkh(pub, self.version)


def chain_set(which: str = "both") -> list[Chain]:
    eth = Chain("eth", "eth", PATHS["eth"][0])
    btc84 = Chain("btc84", "p2wpkh", PATHS["btc"][0], "bc", 0)
    btc44 = Chain("btc44", "p2pkh", PATHS["btc"][1], "bc", 0)
    btc49 = Chain("btc49", "p2sh", PATHS["btc"][2], "bc", 5)
    ltc = Chain("ltc84", "p2wpkh", PATHS["ltc"][0], "ltc", 0)
    doge = Chain("doge", "p2pkh", PATHS["doge"][0], "doge", 30)
    trx = Chain("trx", "eth", PATHS["trx"][0])
    if which == "eth":
        return [eth]
    if which == "btc":
        return [btc84, btc44, btc49]
    if which == "multi":
        return [eth, btc84, ltc, doge, trx]
    if which == "deep":
        # every path a real user plausibly used. Costs 2 extra derivations per
        # candidate (~3x slower) and removes the "valid phrase looked invalid"
        # failure mode for BTC.
        return [eth, btc84, btc49, btc44]
    return [eth, btc84]


def phrase_addresses(phrase: str, chains: Sequence[Chain], passphrase: str = "") -> dict[str, str]:
    """Full, readable path — used by verification and tests (not the hot loop)."""
    seed = to_seed(phrase, passphrase)
    out = {}
    for ch in chains:
        out[ch.name] = ch.address(derive_priv(seed, ch.path))
    return out
