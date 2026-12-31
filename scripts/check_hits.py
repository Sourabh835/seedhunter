#!/usr/bin/env python3
"""check_hits.py — paste bot messages, get the balances.

    python scripts/check_hits.py hits.txt
    pbpaste | python scripts/check_hits.py
    python scripts/check_hits.py            # then paste, Ctrl-Z / Ctrl-D to finish

Works without installing the package (adds src/ to sys.path).
Output: table on stdout + runtime/check_report.txt / .json
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from seedhunter import checker  # noqa: E402

if len(sys.argv) > 1:
    with open(sys.argv[1], encoding="utf-8", errors="ignore") as fh:
        text = fh.read()
else:
    text = sys.stdin.read()

rows = checker.check_text(text)
print(f"\nreport saved: runtime/check_report.txt ({len(rows)} unique addresses)")
