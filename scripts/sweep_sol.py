#!/usr/bin/env python3
"""sweep_sol.py — send the SOL of a mnemonic's accounts to one address.

    python scripts/sweep_sol.py --to <SOL address> --dry-run
    python scripts/sweep_sol.py --to <SOL address>
    python scripts/sweep_sol.py --to <SOL address> --phrase "abandon ... about" --paths sol,sol_legacy,sol_acc1

For every derivation path: derive the ed25519 keypair (solders), read balance,
send (balance - fee) as a SystemProgram transfer, confirm, print the signature.
Priority fee is scaled to the balance so a tiny dust account does not spend
itself on fees.
"""
import argparse
import base64
import json
import sys
import time
import urllib.request

BASE = "/".join(__file__.replace("\\", "/").split("/")[:-2])
sys.path.insert(0, BASE + "/src")
from solders.keypair import Keypair          # noqa: E402
from solders.pubkey import Pubkey            # noqa: E402
from solders.hash import Hash                # noqa: E402
from solders.system_program import transfer, TransferParams  # noqa: E402
from solders.transaction import Transaction  # noqa: E402
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price  # noqa: E402

from seedhunter import core                  # noqa: E402

RPC = "https://api.mainnet-beta.solana.com"
FEE = 5000                                   # lamports per signature
PHRASE = " ".join(["abandon"] * 11 + ["about"])


def rpc(method, params, retries=5):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    for attempt in range(retries):
        try:
            req = urllib.request.Request(RPC, data=body, headers={
                "Content-Type": "application/json", "User-Agent": "Mozilla/5.0 seedhunter"})
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.load(r)
            if "error" in d:
                raise RuntimeError(str(d["error"])[:200])
            return d["result"]
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"{method} retry {attempt}: {exc}\n")
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{method} failed")


def priority_for(balance: int) -> int:
    # 0 on purpose: with a priority fee the fee can exceed what we left behind
    # (InvalidAccountForFee) because the fee is price x CU-limit, not x consumed.
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True)
    ap.add_argument("--phrase", default=PHRASE)
    ap.add_argument("--paths", default="sol,sol_legacy,sol_acc1")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", help="comma list of paths to actually send (default all)")
    a = ap.parse_args()

    dest = Pubkey.from_string(a.to)
    seed = core.to_seed(a.phrase)
    chains = {c.name: c for c in core.chain_set("sol")}
    names = [p.strip() for p in a.paths.split(",") if p.strip() in chains]

    for name in names:
        ch = chains[name]
        kp = Keypair.from_seed(ch.priv(seed))
        sender = kp.pubkey()
        bal = rpc("getBalance", [str(sender), {"commitment": "confirmed"}])["value"]
        # "system-owned" is not enough: a plain wallet is owner=system AND no data
        # (nonce accounts are 80-byte system accounts; SystemProgram.transfer
        # rejects them with "`from` must not carry data").
        info = rpc("getAccountInfo", [str(sender), {"encoding": "base64"}])["value"]
        if (not info or info.get("owner") != "11111111111111111111111111111111"
                or len(info.get("data", [""])[0]) > 0):
            print(f"{name:10} {sender}  not a plain wallet (owner={None if not info else info.get('owner')[:8]}, "
                  f"data={0 if not info else info.get('space')}) -> skip", flush=True)
            continue
        prio = priority_for(bal)
        prio_lamports = 300 * prio            # 300 CU budget x microLamports/CU
        # Solana rejects a fee payer that is left with a non-zero balance below
        # the rent-exempt minimum ("InvalidAccountForFee"), so keep that much.
        out = bal - FEE - prio_lamports - 890_880
        print(f"{name:10} {sender}  bal={bal/1e9:.9f} SOL  priority={prio} "
              f"-> send {out/1e9:.9f} SOL", flush=True)
        if a.dry_run or out <= 0 or (a.only and name not in a.only.split(",")):
            continue
        bh = rpc("getLatestBlockhash", [{"commitment": "finalized"}])["value"]["blockhash"]
        ixs = []
        if prio:
            ixs += [set_compute_unit_limit(300), set_compute_unit_price(prio)]
        ixs.append(transfer(TransferParams(from_pubkey=sender, to_pubkey=dest, lamports=out)))
        tx = Transaction.new_signed_with_payer(ixs, sender, [kp], Hash.from_string(bh))
        sig = rpc("sendTransaction", [base64.b64encode(bytes(tx)).decode(),
                                      {"encoding": "base64", "skipPreflight": False,
                                       "maxRetries": 5}])
        print("   sent", sig, flush=True)
        # confirm
        ok = False
        for _ in range(40):
            time.sleep(1.5)
            st = rpc("getSignatureStatuses", [[str(sig)], {"searchTransactionHistory": True}])
            v = st["value"][0]
            if v and v.get("err") is None and v.get("confirmationStatus") in ("confirmed", "finalized"):
                ok = True
                break
        after = rpc("getBalance", [str(sender), {"commitment": "confirmed"}])["value"]
        print(f"   confirmed={ok}  balance_after={after} lamports", flush=True)


if __name__ == "__main__":
    main()
