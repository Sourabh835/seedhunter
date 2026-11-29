"""Kaggle / Colab worker.

Usage (notebook cell):
    !pip -q install coincurve pycryptodome
    %cd /kaggle/working/seedhunter   # wherever the code dataset is unpacked
    !PYTHONPATH=src python kaggle_worker.py --seconds 36000 --workers 4
"""
import argparse
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE, "src"))

from seedhunter import pipeline, verify
from seedhunter.bloom import Bloom
from seedhunter.cli import discover_filters
from seedhunter.store import Store


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=36000)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--scope", default="both")
    ap.add_argument("--db", default=os.path.join(BASE, "runtime", "seedhunter.db"))
    ap.add_argument("--filters", default=os.path.join(BASE, "data", "filters"))
    a = ap.parse_args()

    filters = discover_filters()
    filters = {k: v for k, v in filters.items() if "canary" not in k} or filters
    print("filters:", {k: round(Bloom.load(v).words.nbytes / 1e6) for k, v in filters.items()}, "MB")
    st = Store(a.db)
    print("queue:", st.counts())

    out = pipeline.run(a.db, filters, a.scope, a.workers, a.seconds, 0, quiet=False)

    st = Store(a.db)
    hits = st.all_hits()
    path = os.path.join(BASE, "runtime", "hits.jsonl")
    with open(path, "w", encoding="utf-8") as fh:
        for row in hits:
            fh.write(json.dumps(row) + "\n")
    print(json.dumps(out))
    print(f"hits: {len(hits)} -> {path}")
    if hits:
        print("verifying…")
        print("confirmed:", verify.verify_pending(a.db, limit=30))
    return 0


if __name__ == "__main__":
    sys.exit(main())
