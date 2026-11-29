"""seedhunter.brainwallet — the pre-BIP39 habit: one password -> SHA256 -> key.

Space is ~2^40 for human passwords instead of 2^128, which is why this class has
historically paid (brainflayer recovered thousands of BTC this way). Cheap to run
alongside, and it catches old wallets that no mnemonic search ever will.
"""
from __future__ import annotations

import hashlib
from typing import Iterator

from . import core

SOURCES = ["brainwallet"]


def priv_from_password(pw: str) -> bytes | None:
    d = hashlib.sha256(pw.strip().encode("utf-8", "ignore")).digest()
    return d if 0 < int.from_bytes(d, "big") < core.N else None


def candidates(paths: list[str]) -> Iterator[tuple[tuple[int, ...], str, float]]:
    """Yields pseudo-index tuples: the priv key packed as 16 u16 words is not
    needed downstream, so we carry the password in a side channel via store
    source tag and re-hash on derive. Simplest: emit the phrase text encoded."""
    for p in paths:
        with open(p, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                pw = line.rstrip("\n")
                if len(pw) >= 4:
                    yield pw, "brainwallet", 0.80


def derive_addresses(pw: str, chains) -> dict[str, str]:
    k = priv_from_password(pw)
    if not k:
        return {}
    return {ch.name: ch.address(k) for ch in chains}
