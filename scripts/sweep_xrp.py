#!/usr/bin/env python3
"""sweep_xrp.py — send all spendable XRP of a mnemonic account to one address.

Deletes zero-balance trust lines first (frees the 0.2 XRP owner reserve each),
then sends balance - account-reserve - fee.

    python scripts/sweep_xrp.py --to rXXXX --dry-run
    python scripts/sweep_xrp.py --to rXXXX
"""
import argparse
import sys

BASE = "/".join(__file__.replace("\\", "/").split("/")[:-2])
sys.path.insert(0, BASE + "/src")

import coincurve  # noqa: E402
from xrpl.clients import JsonRpcClient  # noqa: E402
from xrpl.models.amounts import IssuedCurrencyAmount  # noqa: E402
from xrpl.models.requests import AccountInfo, AccountObjects  # noqa: E402
from xrpl.models.transactions import Payment, TrustSet  # noqa: E402
from xrpl.transaction import submit_and_wait  # noqa: E402
from xrpl.wallet import Wallet  # noqa: E402

from seedhunter import core  # noqa: E402

RPC = "https://s1.ripple.com:51234"
PHRASE = " ".join(["abandon"] * 11 + ["about"])
FEE = 12
BASE_RESERVE = 1_000_000
OWNER_RESERVE = 200_000


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True)
    ap.add_argument("--phrase", default=PHRASE)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    client = JsonRpcClient(RPC)
    ch = [c for c in core.chain_set("xrp")][0]
    priv = ch.priv(core.to_seed(a.phrase))
    pub = coincurve.PrivateKey(priv).public_key.format(compressed=True).hex().upper()
    addr = ch.address(priv)
    wallet = Wallet(public_key=pub, private_key=priv.hex().upper(), master_address=addr)
    print("account", addr, "| derived ok:", addr == wallet.address, flush=True)

    info = client.request(AccountInfo(account=addr, ledger_index="validated")).result
    bal = int(info["account_data"]["Balance"])
    seq = info["account_data"]["Sequence"]
    owners = info["account_data"]["OwnerCount"]
    print(f"balance {bal/1e6:.6f} XRP  seq={seq}  ownerObjects={owners}", flush=True)

    objs = client.request(AccountObjects(account=addr, ledger_index="validated")).result
    lines = [(o["Balance"]["currency"], o["LowLimit"]["issuer"] if o["LowLimit"]["issuer"] != addr
              else o["HighLimit"]["issuer"]) for o in objs.get("account_objects", [])
             if o.get("LedgerEntryType") == "RippleState"]
    print("trust lines:", lines, flush=True)

    if a.dry_run:
        avail = bal - (BASE_RESERVE + OWNER_RESERVE * owners) - FEE
        print(f"dry-run: without clearing lines -> {avail/1e6:.6f} XRP")
        print(f"         after clearing {len(lines)} lines -> {(bal - BASE_RESERVE - FEE - len(lines)*FEE)/1e6:.6f} XRP")
        return

    # 1) clear zero-balance trust lines to free the owner reserve
    for cur, iss in lines:
        ts = TrustSet(account=addr,
                      limit_amount=IssuedCurrencyAmount(currency=cur, issuer=iss, value="0"))
        r = submit_and_wait(ts, client, wallet)
        print("TrustSet", cur, iss[:12], "->", r.result.get("meta", {}).get("TransactionResult"),
              r.result.get("hash", "")[:16], flush=True)

    # 2) recompute and send everything above the reserve
    info = client.request(AccountInfo(account=addr, ledger_index="validated")).result
    bal = int(info["account_data"]["Balance"])
    owners = info["account_data"]["OwnerCount"]
    amount = bal - (BASE_RESERVE + OWNER_RESERVE * owners) - FEE
    print(f"after clear: balance {bal/1e6:.6f} XRP, owners={owners} -> send {amount/1e6:.6f} XRP",
          flush=True)
    pay = Payment(account=addr, destination=a.to, amount=str(amount))
    r = submit_and_wait(pay, client, wallet)
    print("Payment ->", r.result.get("meta", {}).get("TransactionResult"), r.result.get("hash"),
          flush=True)
    info = client.request(AccountInfo(account=addr, ledger_index="validated")).result
    print("balance after:", int(info["account_data"]["Balance"]) / 1e6, "XRP", flush=True)


if __name__ == "__main__":
    main()
