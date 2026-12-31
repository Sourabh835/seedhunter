"""seedhunter.bloom — bloom filter for address matching.

The matching stage is what makes blind mode possible at all: one derived
address is tested against millions of known addresses in RAM, instead of
one HTTP request per candidate (which is ~100x slower).

Storage: numpy uint64 bit-array. 57.2M Bitcoin funded addresses at
p=1e-6 -> ~206 MB, k=20 probes.
"""
from __future__ import annotations

import hashlib
import json
import math
import os

import numpy as np

M64 = 0xFFFFFFFFFFFFFFFF


class Bloom:
    def __init__(self, n_bits: int, k: int, words: np.ndarray | None = None):
        self.n_bits = n_bits
        self.k = k
        self.n_words = (n_bits + 63) // 64
        self.words = words if words is not None else np.zeros(self.n_words, dtype=np.uint64)
        self.count = 0
        self.readonly = False

    # ---- sizing -----------------------------------------------------
    @classmethod
    def sized_for(cls, capacity: int, p: float = 1e-6) -> "Bloom":
        n_bits = int(math.ceil(-capacity * math.log(p) / (math.log(2) ** 2)))
        k = max(1, int(round((n_bits / capacity) * math.log(2))))
        return cls(n_bits, k)

    # ---- hashing ----------------------------------------------------
    @staticmethod
    def _h2(addr: str) -> tuple[int, int]:
        d = hashlib.blake2b(addr.encode("ascii", "ignore"), digest_size=16).digest()
        return int.from_bytes(d[:8], "little"), int.from_bytes(d[8:], "little") | 1

    def add(self, addr: str) -> None:
        h1, h2 = self._h2(addr)
        nb, words, mask = self.n_bits, self.words, M64
        for i in range(self.k):
            idx = (h1 + i * h2) % nb
            words[idx >> 6] |= np.uint64(1 << (idx & 63))
        self.count += 1

    def __contains__(self, addr: str) -> bool:
        h1, h2 = self._h2(addr)
        nb, words = self.n_bits, self.words
        for i in range(self.k):
            idx = (h1 + i * h2) % nb
            if not (int(words[idx >> 6]) >> (idx & 63)) & 1:
                return False
        return True

    def bulk_contains(self, addrs: list[str]) -> list[bool]:
        return [a in self for a in addrs]

    # ---- persistence ------------------------------------------------
    def save(self, path: str, meta: dict | None = None) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        np.save(path, self.words)
        m = {"n_bits": self.n_bits, "k": self.k, "count": self.count,
             "bytes": int(self.words.nbytes)}
        m.update(meta or {})
        with open(path + ".json", "w", encoding="utf-8") as fh:
            json.dump(m, fh, indent=2)

    @classmethod
    def load(cls, path: str) -> "Bloom":
        with open(path + ".json", encoding="utf-8") as fh:
            meta = json.load(fh)
        # mmap: workers share one page-cache copy instead of 4 x 212 MB of RSS
        words = np.load(path if path.endswith(".npy") else path + ".npy", mmap_mode="r")
        b = cls(meta["n_bits"], meta["k"], words)
        b.readonly = True
        b.count = meta.get("count", 0)
        return b

    def fill_ratio(self) -> float:
        return float(np.count_nonzero(self.words)) / self.n_words


def add_stream(bloom_path: str, capacity: int, p: float = 1e-6, meta: dict | None = None):
    """Builder used by `python -m seedhunter.bloom --build` (reads addrs on stdin).

    Batched + vectorised: a per-address Python loop over 30M addresses takes
    ~10 minutes, this does the bitset updates with numpy (~20x faster) while
    producing the exact same filter bits (same blake2b double hashing).
    """
    import sys

    import numpy as np

    b = Bloom.sized_for(capacity, p)
    nb, k, words = b.n_bits, b.k, b.words
    n = 0
    batch: list[str] = []

    def flush(items: list[str]) -> None:
        m = len(items)
        h1 = np.empty(m, dtype=np.uint64)
        h2 = np.empty(m, dtype=np.uint64)
        for j, a in enumerate(items):
            d = hashlib.blake2b(a.encode("ascii", "ignore"), digest_size=16).digest()
            h1[j] = int.from_bytes(d[:8], "little") % nb
            h2[j] = (int.from_bytes(d[8:], "little") | 1) % nb
        for i in range(k):
            # h1/h2 are already < nb so i*h2 cannot wrap uint64 (i < 20)
            idx = (h1 + np.uint64(i) * h2) % np.uint64(nb)
            np.bitwise_or.at(words, idx >> np.uint64(6),
                             np.uint64(1) << (idx & np.uint64(63)))

    for line in sys.stdin:
        a = line.strip().split("\t")[0]
        if a:
            batch.append(a)
            n += 1
            if len(batch) >= 500_000:
                flush(batch)
                batch.clear()
            if n % 5_000_000 == 0:
                print(f"  ... {n:,} addresses", file=sys.stderr, flush=True)
    if batch:
        flush(batch)
    b.count = n
    b.save(bloom_path, meta)
    print(json.dumps({"added": n, "bits": b.n_bits, "k": b.k,
                      "mb": round(b.words.nbytes / 1e6, 1),
                      "fill": round(b.fill_ratio(), 4)}))
    return n


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--build", metavar="OUT.npy")
    ap.add_argument("--capacity", type=int, default=60_000_000)
    ap.add_argument("--fpr", type=float, default=1e-6)
    ap.add_argument("--meta", default="{}")
    a = ap.parse_args()
    if a.build:
        add_stream(a.build, a.capacity, a.fpr, json.loads(a.meta))
    else:
        ap.print_help()
