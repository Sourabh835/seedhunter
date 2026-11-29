"""seedhunter.daily — one entry point for the cron/daily server run.

Order: mine new public text -> generate -> search -> verify hits -> report.
Safe to run on a schedule: everything is resumable and deduped, so a short run
never wastes work and an interrupted run continues where it stopped.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from seedhunter import generators as G, notify, pipeline, verify
from seedhunter.cli import DB, corpus, discover_filters
from seedhunter.store import Store


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=3600, help="search budget")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--mine", action="store_true", help="pull fresh public text first")
    ap.add_argument("--gen", action="store_true", help="add corpus/markov/breach candidates")
    ap.add_argument("--markov-n", type=int, default=20_000)
    ap.add_argument("--breach", default=os.path.join(os.path.dirname(DB), "..", "data", "corpus", "breach_sample.txt"))
    ap.add_argument("--verify-limit", type=int, default=25)
    a = ap.parse_args()

    st = Store(DB)
    t0 = time.time()
    added = 0
    if a.mine:
        from seedhunter import mining
        added += st.add_many(mining.mine_all())
    if a.gen:
        files = corpus()
        for tag in ("quotes", "scripture", "lyrics"):
            sel = [f for f in files if tag in os.path.basename(f)]
            if sel:
                added += st.add_many(G.from_text(sel, "quote" if tag == "quotes" else tag))
        if os.path.exists(a.breach):
            added += st.add_many(G.from_breach([a.breach]))
        if files:
            added += st.add_many(G.markov(files, n=a.markov_n))
        added += st.add_many(G.patterns())

    filters = discover_filters()
    out = {"phrases": 0, "hits": 0, "secs": 0}
    if filters:
        want = {k: v for k, v in filters.items() if "canary" not in k}
        out = pipeline.run(DB, want or filters, "both", a.workers, a.seconds, 0, quiet=True)
    live = verify.verify_pending(DB, limit=a.verify_limit) if out["hits"] else 0

    c = st.counts()
    msg = (f"seedhunter daily\n"
           f"added {added:,} candidates\n"
           f"searched {out['phrases']:,} valid phrases in {out['secs']}s\n"
           f"hits {out['hits']}  live-confirmed {live}\n"
           f"queue: pending {c['pending']:,} / total {c['total']:,}\n"
           f"elapsed {int(time.time()-t0)}s")
    print(msg)
    notify.send(msg)
    with open(os.path.join(os.path.dirname(DB), "daily.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": int(time.time()), "added": added, **out, "live": live,
                             "pending": c["pending"]}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
