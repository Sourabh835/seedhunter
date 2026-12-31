#!/usr/bin/env python3
"""Enumerate every XRP Ledger AccountRoot address (all funded accounts).

ledger_data (type=account) pages through the ledger state with a marker. Public
nodes cost `limit` units against a quota (~10 000 units / 60 s per host) and
return ~0.42 x limit entries, so the ledger index is pinned (marker stays valid)
and three hosts are used round-robin. Checkpointed after every page; a stale
marker just restarts from the pinned ledger (build-time dedupe handles dupes).

    python scripts/enum_xrp.py            # writes/appends runtime/xrp_accounts.txt
"""
import json
import os
import sys
import time
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNTIME = os.path.join(BASE, "runtime")
OUT = os.path.join(RUNTIME, "xrp_accounts.txt")
MARK = os.path.join(RUNTIME, "xrp_enum.marker")
URLS = ["https://xrplcluster.com", "https://xrpl.ws",
        "https://ripple-mainnet.gateway.tatum.io"]
LIMIT = 9999


def rpc(url: str, payload: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "Mozilla/5.0 seedhunter"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)


def main() -> int:
    os.makedirs(RUNTIME, exist_ok=True)
    marker = ledger_index = None
    if os.path.exists(MARK):
        saved = json.load(open(MARK))
        if saved.get("done"):
            print("enumeration already complete:", OUT)
            return 0
        marker, ledger_index = saved.get("marker"), saved.get("ledger_index")
    n = 0
    fh = open(OUT, "a", encoding="utf-8")
    t0 = time.time()
    calls = 0
    host = 0
    while True:
        params = {"ledger_index": ledger_index or "validated", "type": "account",
                  "limit": LIMIT}
        if marker:
            params["marker"] = marker
        res = None
        for attempt in range(40):
            url = URLS[host % len(URLS)]
            host += 1
            try:
                d = rpc(url, {"method": "ledger_data", "params": [params]})
                res = d.get("result")
                if res and res.get("state") is not None and not res.get("error"):
                    break
                err = str((res or {}).get("error", "")) + str(d.get("error", ""))
                res = None
                if "invalidParams" in err or "marker" in err.lower():
                    marker = None          # stale marker -> restart from pinned ledger
                    params.pop("marker", None)
                sys.stderr.write(f"retry {attempt} {url}: {err[:60]}\n")
                time.sleep(9 if "tooBusy" in err or "rate" in err.lower() else 2)
            except Exception as exc:  # noqa: BLE001
                sys.stderr.write(f"retry {attempt} {url}: {exc}\n")
                time.sleep(3)
        if res is None:
            sys.stderr.write("no answer after 40 tries, sleeping 60s\n")
            time.sleep(60)
            continue
        if ledger_index is None:
            lg = res.get("ledger") or {}
            ledger_index = res.get("ledger_index") or lg.get("ledger_index")
        for e in res.get("state", []):
            acc = e.get("Account")
            if acc:
                fh.write(acc + "\n")
                n += 1
        m2 = res.get("marker")
        calls += 1
        fh.flush()
        if not m2:
            marker = None
            json.dump({"marker": None, "ledger_index": ledger_index, "done": True},
                      open(MARK, "w"))
            print(f"DONE accounts_written={n} calls={calls} in {(time.time()-t0)/60:.1f} min",
                  flush=True)
            break
        marker = m2
        json.dump({"marker": marker, "ledger_index": ledger_index}, open(MARK, "w"))
        if calls % 5 == 0:
            el = time.time() - t0
            print(f"calls={calls} written={n} {n/max(el,1):.0f} addr/s", flush=True)
    fh.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
