#!/usr/bin/env python3
"""harvest_seeds.py — stealer logs / dumps -> BIP39 seeds -> balances.

    python scripts/harvest_seeds.py logs.txt
    python scripts/harvest_seeds.py logs.txt --accounts 0,7 --no-check
    cat logs.txt | python scripts/harvest_seeds.py

Thin wrapper around `seedhunter.cli harvest` (works without installing).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from seedhunter import cli  # noqa: E402

if __name__ == "__main__":
    argv = ["harvest"] + sys.argv[1:]
    raise SystemExit(cli.main(argv))
