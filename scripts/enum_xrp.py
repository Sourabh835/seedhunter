#!/usr/bin/env python3
"""Enumerate every XRP Ledger AccountRoot address (all funded accounts).

ledger_data with type=account pages through the ledger state with a marker.
Public nodes return ~4.2k entries per call with limit=9999 and then throttle
(tooBusy, 2000 units / 10 s per host), so we alternate hosts, sleep on
tooBusy, and checkpoint the marker after every page (resumable).

    python scripts/enum_xrp.py            # writes runtime/xrp_accounts.txt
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
URLS = ["https://xrplcluster.com", "https://xrpl.ws"]
LIMIT = 9999


def rpc(url: str, payload: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "Mozilla/5.0 seedhunter"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)


def main() -> int:
    os.makedirs(RUNTIME, exist_ok=True)
    marker = None
    if os.path.exists(MARK):
        saved = json.load(open(MARK))
        if saved.get("done"):
            print("enumeration already complete:", OUT)
            return 0
        marker = saved.get("marker")
    n = sum(1 for _ in open(OUT)) if os.path.exists(OUT) else 0
    mode = "a" if marker and os.path.exists(OUT) else "w"
    fh = open(OUT, mode)
    t0 = time.time()
    calls = 0
    host = 0
    while True:
        params = {"ledger_index": "validated", "type": "account", "limit": LIMIT}
        if marker:
            params["marker"] = marker
        res = None
        for attempt in range(12):
            url = URLS[host % len(URLS)]
            host += 1
            try:
                d = rpc(url, {"method": "ledger_data", "params": [params]})
                res = d.get("result")
                if res and res.get("state") is not None and not res.get("error"):
                    break
                res = None
                err = (d.get("result") or {}).get("error", "")
                if "tooBusy" in err or "rate" in err.lower():
                    time.sleep(8)
                else:
                    time.sleep(2)
            except Exception as exc:  # noqa: BLE001
                sys.stderr.write(f"retry {attempt} {url}: {exc}\n")
                time.sleep(2)
        if res is None:
            sys.stderr.write("giving up at call %d\n" % calls)
            break
        state = res.get("state", [])
        for e in state:
            acc = e.get("Account")
            if acc:
                fh.write(acc + "\n")
                n += 1
        marker = res.get("marker")
        calls += 1
        fh.flush()
        json.dump({"marker": marker, "ledger_index": res.get("ledger", {}).get("ledger_index")},
                  open(MARK, "w"))
        if calls % 10 == 0:
            el = time.time() - t0
            print(f"calls={calls} accounts={n} {n/el:.0f} addr/s", flush=True)
        if not marker:
            break
    fh.close()
    json.dump({"marker": None, "done": True}, open(MARK, "w"))
    print(f"DONE accounts={n} calls={calls} in {(time.time()-t0)/60:.1f} min", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
