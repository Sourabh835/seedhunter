"""seedhunter.verify — authoritative check of a bloom hit.

A bloom hit is a candidate, not a finding. Rules here, all tested by
tests/test_no_false_negatives.py:

1. Re-derive from the PHRASE, never trust the address that hit the filter.
2. Sweep the full matrix: BIP39 passphrase candidates x account 0..N x
   address index 0..N x every derivation path we believe people use.
3. Chain-appropriate explorers: mempool.space + blockstream for BTC,
   litecoinspace.org for LTC, blockcypher for DOGE, public RPC for ETH
   (Blockchair for ERC-20 when it is not rate-limiting us).
4. Never report "empty" from one failed request — retry before concluding.

`probe()` is the fast path: one lookup on the address that actually hit the
filter, which also tells "used wallet, now empty" (received > 0) apart from a
plain bloom false positive (received == 0). `--deep` runs the full sweep.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from . import core, eligibility
from .store import Store

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RUNTIME = os.environ.get("SEEDHUNTER_RUNTIME") or os.path.join(BASE, "runtime")

UA = {"User-Agent": "seedhunter/1.0"}
PASS_PHRASES = ["", "1234", "password", "12345678", "123456"]

# chain -> (address kind, path template, hrp, base58 version)
MATRIX = {
    "eth":   ("eth",    "m/44'/60'/{a}'/0/{i}", "bc", 0),
    "btc84": ("p2wpkh", "m/84'/0'/{a}'/0/{i}",  "bc", 0),
    "btc44": ("p2pkh",  "m/44'/0'/{a}'/0/{i}",  "bc", 0),
    "btc49": ("p2sh",   "m/49'/0'/{a}'/0/{i}",  "bc", 5),
    "ltc84": ("p2wpkh", "m/84'/2'/{a}'/0/{i}",  "ltc", 0),
    "ltc44": ("p2pkh",  "m/44'/2'/{a}'/0/{i}",  "ltc", 48),
    "ltc49": ("p2sh",   "m/49'/2'/{a}'/0/{i}",  "ltc", 50),
    "doge":  ("p2pkh",  "m/44'/3'/{a}'/0/{i}",  "doge", 30),
}

ETH_RPCS = ("https://ethereum-rpc.publicnode.com", "https://cloudflare-eth.com")


def _get(url: str, timeout: int = 25, retries: int = 3):
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as exc:
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise last  # type: ignore[misc]


def _esplora(url: str, timeout: int = 15) -> tuple[int, int, int] | None:
    """(balance, received, tx_count) in the chain's smallest unit."""
    try:
        cs = _get(url, retries=2, timeout=timeout).get("chain_stats", {})
        recv = int(cs.get("funded_txo_sum", 0))
        return recv - int(cs.get("spent_txo_sum", 0)), recv, int(cs.get("tx_count", 0))
    except Exception:
        return None


def _btc_stats(addr: str) -> tuple[int, int, int] | None:
    # blockstream first: mempool.space hangs on some networks (100% packet loss
    # on the TLS handshake), and a hung explorer must not stall the whole check
    for url, to in ((f"https://blockstream.info/api/address/{addr}", 15),
                    (f"https://mempool.space/api/address/{addr}", 10)):
        s = _esplora(url, timeout=to)
        if s is not None:
            return s
    return None


def _ltc_stats(addr: str) -> tuple[int, int, int] | None:
    for url in (f"https://litecoinspace.org/api/address/{addr}",
                f"https://blockstream.info/litecoin/api/address/{addr}"):
        s = _esplora(url)
        if s is not None:
            return s
    return None


def _doge_stats(addr: str) -> tuple[int, int, int] | None:
    try:
        d = _get(f"https://api.blockcypher.com/v1/doge/main/addrs/{addr}/balance", retries=2)
        return int(d.get("balance") or 0), int(d.get("total_received") or 0), int(d.get("n_tx") or 0)
    except Exception:
        pass
    try:
        d = _get(f"https://dogechain.info/api/v1/address/balance/{addr}", retries=2)
        koinu = int(round(float(d.get("balance") or 0) * 1e8))
        return koinu, koinu, 0
    except Exception:
        return None


def _rpc_balance(url: str, addr: str) -> int:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_getBalance",
                       "params": [addr, "latest"]}).encode()
    req = urllib.request.Request(url, data=body, headers={**UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.load(r)
    if "result" not in d:
        raise ValueError(d.get("error"))
    return int(d["result"], 16)


def _eth_stats(addr: str) -> tuple[int, int | None, int | None] | None:
    bal = None
    for url in ETH_RPCS:
        try:
            bal = _rpc_balance(url, addr)
            break
        except Exception:
            continue
    if bal is None:
        return None
    # ERC-20 + received live on Blockchair, which rate-limits hard; the balance
    # is what decides a hit. tx count comes from the node (cheap) so a 0-ETH
    # address can still be called "used" instead of "never funded".
    tx = None
    for url in ETH_RPCS:
        try:
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_getTransactionCount",
                               "params": [addr, "latest"]}).encode()
            req = urllib.request.Request(url, data=body,
                                         headers={**UA, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                tx = int(json.load(r)["result"], 16)
            break
        except Exception:
            continue
    return bal, None, tx


def _trx_stats(addr: str) -> tuple[int, int | None, int | None] | None:
    try:
        body = json.dumps({"address": addr, "visible": True}).encode()
        req = urllib.request.Request("https://api.trongrid.io/wallet/getaccount", data=body,
                                     headers={**UA, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.load(r)
        op = (d.get("owner_permission") or {}).get("keys") or []
        ap = d.get("active_permission") or []
        aop = op[0] if op else {}
        oks = aop.get("keys") or []
        aks = (ap[0].get("keys") if ap else []) or []
        info = {"address": addr,
                "owner_key": oks[0].get("address") if len(oks) == 1 else (None if oks else addr),
                "owner_n": len(oks) or 1,
                "owner_threshold": aop.get("threshold", 1) or 1,
                "active_key": aks[0].get("address") if len(aks) == 1 else (None if aks else addr),
                "active_n": len(aks) or 1,
                "active_threshold": (ap[0].get("threshold", 1) if ap else 1) or 1}
        return int(d.get("balance") or 0), None, None, info
    except Exception:
        return None


def _xrp_stats(addr: str) -> tuple[int, int | None, int | None] | None:
    try:
        body = json.dumps({"method": "account_info", "params": [
            {"account": addr, "ledger_index": "validated", "strict": True}]}).encode()
        for url in ("https://xrplcluster.com", "https://s1.ripple.com:51234"):
            try:
                req = urllib.request.Request(url, data=body,
                                             headers={**UA, "Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    d = json.load(r)
                ac = d["result"]["account_data"]
                return (int(ac["Balance"]), None, None,
                        {"flags": int(ac.get("Flags", 0)),
                         "regular_key": ac.get("RegularKey")})
            except Exception:
                continue
        return None
    except Exception:
        return None


def _sol_stats(addr: str) -> tuple[int, int | None, int | None] | None:
    try:
        # getMultipleAccounts (not getBalance) so the owner + data size come
        # back with the balance: that is what decides spendability.
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getMultipleAccounts",
                           "params": [[addr], {"encoding": "base64",
                                               "dataSlice": {"offset": 0, "length": 0}}]}).encode()
        req = urllib.request.Request("https://api.mainnet-beta.solana.com", data=body,
                                     headers={**UA, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.load(r)
        v = d["result"]["value"][0]
        if not v:
            return 0, None, None, {"owner": None, "space": 0}
        return (int(v["lamports"]), None, None,
                {"owner": v.get("owner"), "space": int(v.get("space") or 0)})
    except Exception:
        return None


def probe(name: str, addr: str) -> dict:
    """One address, one chain: balance + lifetime received + tx count.

    balance None  -> explorers unreachable (do NOT call it empty)
    received > 0  -> the address was really used at some point (a real wallet
                     that has since been emptied), not a bloom false positive
    received == 0 -> nothing ever arrived; bloom false positive
    """
    if name == "eth":
        s = _eth_stats(addr)
    elif name.startswith("btc"):
        s = _btc_stats(addr)
    elif name.startswith("ltc"):
        s = _ltc_stats(addr)
    elif name == "doge":
        s = _doge_stats(addr)
    elif name == "trx":
        s = _trx_stats(addr)
    elif name == "xrp":
        s = _xrp_stats(addr)
    elif name.startswith("sol"):
        s = _sol_stats(addr)
    else:
        s = None
    if s is None:
        return {"chain": name, "addr": addr, "balance": None, "received": None, "tx": None}
    out = {"chain": name, "addr": addr, "balance": s[0], "received": s[1], "tx": s[2]}
    if len(s) > 3 and s[3]:
        out["info"] = s[3]
    return out


_UNIT = {"eth": ("ETH", 10 ** 18), "btc": ("BTC", 10 ** 8),
         "ltc": ("LTC", 10 ** 8), "doge": ("DOGE", 10 ** 8),
         "trx": ("TRX", 10 ** 6), "xrp": ("XRP", 10 ** 6), "sol": ("SOL", 10 ** 9)}


def fmt_probe(name: str, p: dict) -> str:
    """One human line about a probe (used by the Telegram alert and verify)."""
    base = ("btc" if name.startswith("btc") else "ltc" if name.startswith("ltc")
            else "sol" if name.startswith("sol") else name)
    sym, div = _UNIT.get(base, (name.upper(), 1))
    if p.get("balance") is None:
        return f"balance: {sym} - explorer unreachable, run: cli verify"
    bal = p["balance"] / div
    recv = (p.get("received") or 0) / div
    tx = p.get("tx") or 0
    if bal > 0:
        tag = ""
        inf = p.get("info")
        if inf and base == "sol":
            tag = f"  [{eligibility.sol(inf)}]"
        elif inf and base == "xrp":
            tag = f"  [{eligibility.xrp(inf)}]"
        elif inf and base == "trx":
            tag = f"  [{eligibility.trx(inf)}]"
        return f"balance: {bal:.8f} {sym}  <-- LIVE{tag}"
    if recv > 0:
        return f"balance: 0 {sym} - used wallet, received {recv:.8f} ({tx} tx), now empty"
    if tx:
        return f"balance: 0 {sym} - used wallet, {tx} tx, now empty"
    if p.get("received") is not None or p.get("tx") is not None:
        if recv == 0 or tx == 0:
            return "balance: 0 - bloom false positive (never funded)"
    return f"balance: 0 {sym} - no funds (history not tracked)"


def _eth_tokens(addr: str) -> list:
    try:
        d = _get(f"https://api.blockchair.com/ethereum/dashboards/address/{addr}?erc_20=true",
                 timeout=15, retries=1)
        return d["data"][addr.lower()].get("erc_20") or []
    except Exception:
        return []


def _eth_token_balances(addr: str) -> list:
    """USDT/USDC balances for an ETH address (eth_call balanceOf, no API key)."""
    out = []
    for sym, (tok, dec) in (("USDT", ("0xdac17f958d2ee523a2206206994597c13d831ec7", 6)),
                            ("USDC", ("0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48", 6))):
        data = "0x70a08231" + addr.lower().replace("0x", "").rjust(64, "0")
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                           "params": [{"to": tok, "data": data}, "latest"]}).encode()
        for url in ETH_RPCS:
            try:
                req = urllib.request.Request(url, data=body,
                                             headers={**UA, "Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    res = (json.load(r).get("result") or "0x")
                if res and res != "0x":
                    val = int(res, 16)
                    if val:
                        out.append((sym, val / 10 ** dec))
                break
            except Exception:
                continue
    return out


def _trx_tokens(addr: str) -> list:
    """TRC-20 balances (TronGrid /v1/accounts -> trc20 list)."""
    try:
        d = _get(f"https://api.trongrid.io/v1/accounts/{addr}", timeout=20, retries=1)
        rows = (d.get("data") or [{}])[0].get("trc20") or []
        out = []
        for row in rows:
            for contract, bal in row.items():
                if int(bal or 0) > 0:
                    sym = "USDT" if contract == "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t" else contract[:8]
                    div = 10 ** 6 if contract == "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t" else 10 ** 6
                    out.append((sym, int(bal) / div))
        return out
    except Exception:
        return []


def _sol_tokens(owner: str) -> list:
    """SPL token balances for a SOL owner address (jsonParsed, no API key)."""
    try:
        body = json.dumps({"jsonrpc": "2.0", "id": 1,
                           "method": "getTokenAccountsByOwner",
                           "params": [owner,
                                      {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"},
                                      {"encoding": "jsonParsed"}]}).encode()
        req = urllib.request.Request("https://api.mainnet-beta.solana.com", data=body,
                                     headers={**UA, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.load(r)
        names = {"Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
                 "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
                 "So11111111111111111111111111111111111111112": "wSOL"}
        out = []
        for v in d.get("result", {}).get("value", []):
            info = v["account"]["data"]["parsed"]["info"]
            amt = float(info["tokenAmount"]["uiAmount"] or 0)
            if amt:
                mint = info["mint"]
                out.append((names.get(mint, mint[:8]), amt))
        return out
    except Exception:
        return []


def lookup_default(name: str, addr: str) -> tuple[int | None, list]:
    """Native balance + token holdings. Tokens are checked even when the native
    balance is 0: a wallet can hold USDT/USDC with no native coin at all."""
    p = probe(name, addr)
    bal = p["balance"]
    toks = []
    if name == "eth":
        toks = (_eth_tokens(addr) if bal else []) + _eth_token_balances(addr)
    elif name.startswith("sol"):
        toks = _sol_tokens(addr)
    elif name == "trx":
        toks = _trx_tokens(addr)
    return bal, toks


def check_phrase(phrase: str, chains: list[str] | None = None, passphrases=PASS_PHRASES,
                 accounts: int = 4, addresses: int = 4, pause: float = 0.32,
                 lookup=None) -> list[dict]:
    """Full sweep for one phrase. Returns every funded address found.

    `lookup(chain_name, address) -> (balance, tokens)` is injectable so the sweep
    logic is testable without network access.
    """
    lookup = lookup or lookup_default
    extra = [c for c in core.chain_set("all")
             if (chains is None and c.name not in MATRIX)
             or (chains is not None and c.name in chains and c.name not in MATRIX)]
    chains = list(MATRIX) if chains is None else [n for n in chains if n in MATRIX]
    found: list[dict] = []
    for pp in passphrases:
        seed = core.to_seed(phrase, pp)
        for name in chains:
            kind, tmpl, hrp, ver = MATRIX[name]
            ch = core.Chain(name, kind, core.Path("m/0'"), hrp, ver)
            for a in range(accounts):
                for i in range(addresses):
                    ch.path = core.Path(tmpl.format(a=a, i=i))
                    addr = ch.address(ch.priv(seed))
                    bal, toks = lookup(name, addr)
                    if pause:
                        time.sleep(pause)
                    if bal or toks:
                        found.append({"chain": name, "addr": addr, "bal": str(bal or 0),
                                      "tokens": json.dumps(toks[:10]), "path": ch.path.raw,
                                      "passphrase": pp})
        for ch in extra:  # trx, xrp, sol, sol_legacy, sol_acc1 (standard path each)
            addr = ch.address(ch.priv(seed))
            bal, toks = lookup(ch.name, addr)
            if pause:
                time.sleep(pause)
            if bal or toks:
                found.append({"chain": ch.name, "addr": addr, "bal": str(bal or 0),
                              "tokens": json.dumps(toks[:10]), "path": ch.path.raw,
                              "passphrase": pp})
        if found:
            break  # a passphrase hit is enough; other passphrases only if empty
    return found


def verify_pending(db_path: str, limit: int = 20, notify=None, deep: bool = False,
                   pause: float = 0.32) -> int:
    """Check the addresses that hit the filter, one API call each.

    fast (default): probe the hit address itself -> 3 verdicts (LIVE / used-empty
    / false positive). deep: also run the full passphrase x path x account sweep
    and report any funded sibling address.
    """
    st = Store(db_path)
    rows = st.pending_hits()[:limit]
    confirmed = 0
    live_rows, used_rows, dead_rows = [], [], []
    for hid, phrase, chain, addr, _source in rows:
        p = probe(chain, addr)
        if p["balance"] is None:
            print(f"  ?  {chain:6} {addr}  explorers unreachable — left pending")
            continue
        hits = check_phrase(phrase, pause=pause) if deep else []
        if not hits and p["balance"]:
            hits = [{"chain": chain, "addr": addr, "bal": str(p["balance"]), "tokens": "[]",
                     "path": "(hit address)", "passphrase": ""}]
        if hits:
            first = hits[0]
            st.db.execute("UPDATE hits SET balance=?, tokens=? WHERE id=?",
                          (first["bal"], first["tokens"], hid))
            msg = (f"LIVE WALLET\n{phrase}\n{first['chain']} {first['addr']}\n"
                   f"balance={first['bal']} tokens={first['tokens'][:120]}\n"
                   f"path={first['path']}")
            print("  " + msg.replace("\n", " | "))
            if notify:
                notify.send(msg)
            confirmed += 1
            live_rows.append((phrase, first["chain"], first["addr"], fmt_probe(first["chain"], p)))
        else:
            st.db.execute("UPDATE hits SET balance='0', tokens=? WHERE id=?",
                          (json.dumps(p), hid))
            line = f"{phrase} | {chain}: {addr} | {fmt_probe(chain, p)}"
            if p["received"]:
                print(f"  ~  {chain:6} {addr}  used wallet, now empty "
                      f"(received={p['received']}, tx={p['tx']})")
                used_rows.append(line)
            else:
                print(f"  .  {chain:6} {addr}  bloom false positive (never funded)")
                dead_rows.append(line)
    _write_report(live_rows, used_rows, dead_rows)
    return confirmed


def _write_report(live: list, used: list, dead: list) -> None:
    """One text file with the hits grouped by what they are worth.

    runtime/hits_report.txt : LIVE / used-empty / false-positive sections
    runtime/watchlist.txt   : used-empty wallets only, `chain|addr|phrase`
                              (real wallets that may receive funds again)
    """
    os.makedirs(RUNTIME, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime())
    with open(os.path.join(RUNTIME, "hits_report.txt"), "a", encoding="utf-8") as fh:
        fh.write(f"\n=== verified {stamp} ===\n")
        fh.write(f"LIVE (balance > 0): {len(live)}\n")
        for line in live:
            fh.write(f"  LIVE  {line}\n")
        fh.write(f"USED, now empty (real wallet): {len(used)}\n")
        for line in used:
            fh.write(f"  USED  {line}\n")
        fh.write(f"FALSE POSITIVE (never funded): {len(dead)}\n")
        for line in dead:
            fh.write(f"  DEAD  {line}\n")
    if used:
        with open(os.path.join(RUNTIME, "watchlist.txt"), "a", encoding="utf-8") as fh:
            for line in used:
                parts = line.split(" | ")
                phrase = parts[0]
                chain, addr = parts[1].split(": ", 1)
                fh.write(f"{chain}|{addr}|{phrase}\n")


def watch_once(db_path: str, notify=None, limit: int = 500) -> dict:
    """Re-probe wallets that are REAL but empty; alert if balance arrived.

    Only rows the verifier marked "used wallet, now empty" are polled, so the
    noise of bloom false positives costs nothing.
    """
    st = Store(db_path)
    rows = st.db.execute(
        "SELECT id, phrase, chain, addr, tokens FROM hits WHERE balance='0' "
        "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    checked = live = 0
    for hid, phrase, chain, addr, toks in rows:
        try:
            meta = json.loads(toks or "{}")
        except Exception:
            meta = {}
        if not isinstance(meta, dict) or not (meta.get("received") or 0) > 0:
            continue
        p = probe(chain, addr)
        checked += 1
        if p["balance"] is None:
            continue
        if p["balance"] > 0:
            st.db.execute("UPDATE hits SET balance=?, tokens=? WHERE id=?",
                          (str(p["balance"]), json.dumps(p), hid))
            line = f"LIVE WALLET (was empty)\n{phrase}\n{chain}: {addr}\n{fmt_probe(chain, p)}"
            print("  " + line.replace("\n", " | "))
            if notify:
                notify.live(phrase, chain, addr, str(p["balance"]))
            live += 1
    return {"checked": checked, "live": live}
