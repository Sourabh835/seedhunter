"""seedhunter.checker — paste bot messages, get the balances.

Takes any free text (Telegram alert dump, explorer links, plain address list),
pulls out every address, dedupes, probes the right explorer per chain and prints
one table sorted: LIVE (balance > 0) -> used but empty -> never funded.

    python -m seedhunter.cli check --file hits.txt
    pbpaste | python -m seedhunter.cli check
    python scripts/check_hits.py hits.txt
"""
from __future__ import annotations

import json
import os
import re
import time

from . import eligibility, verify

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RUNTIME = os.environ.get("SEEDHUNTER_RUNTIME") or os.path.join(BASE, "runtime")

# address shape -> chain when the label is missing
SPECS = [
    ("eth", r"0x[0-9a-fA-F]{40}"),
    ("ltc84", r"ltc1[a-z0-9]{25,62}"),
    ("btc84", r"bc1q[a-z0-9]{25,62}"),
    ("doge", r"D[5-9A-HJ-NP-U][1-9A-HJ-NP-Za-km-z]{32}"),
    ("trx", r"T[1-9A-HJ-NP-Za-km-z]{33}"),
    ("xrp", r"r[1-9A-HJ-NP-Za-km-z]{24,34}"),
    ("ltc44", r"L[1-9A-HJ-NP-Za-km-z]{25,34}"),
    ("ltc49", r"M[1-9A-HJ-NP-Za-km-z]{25,34}"),
    ("btc49", r"3[1-9A-HJ-NP-Za-km-z]{25,34}"),
    ("btc44", r"1[1-9A-HJ-NP-Za-km-z]{25,34}"),
    ("sol", r"[1-9A-HJ-NP-Za-km-z]{43,44}"),
]
_SPECS_BOUNDED = [(c, r"(?<![0-9A-Za-z])" + p + r"(?![0-9A-Za-z])") for c, p in SPECS]
_LABEL = re.compile(r"^\s*([A-Za-z0-9_]+)\s*[:=]\s*(\S+)\s*$")
_PHRASE = re.compile(r"^[a-z]+(?: [a-z]+){11}$")
KNOWN = {"eth", "ltc", "ltc44", "ltc49", "ltc84", "btc", "btc44", "btc49", "btc84",
         "doge", "trx", "xrp", "sol"}


def family(chain: str) -> str:
    return "ltc" if chain.startswith("ltc") else "btc" if chain.startswith("btc") else chain


def _chain_of(addr: str, label: str = "") -> str | None:
    lab = (label or "").lower()
    if lab in KNOWN:
        return lab
    for chain, pat in SPECS:
        if re.fullmatch(pat, addr):
            return chain
    if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", addr):
        return "sol"          # only as a bare base58 string; label gives it away
    return None


def extract(text: str) -> list[dict]:
    """[(chain, addr, phrase)] from a pasted alert log."""
    out: list[dict] = []
    seen: set[str] = set()
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = _LABEL.match(line)
        if not m:
            continue
        label, addr = m.group(1), m.group(2).strip("`'\"(),;[]")
        chain = _chain_of(addr, label)
        if not chain or addr.lower() in seen:
            continue
        phrase = ""
        for j in (i - 1, i - 2):
            if j >= 0:
                cand = lines[j].strip()
                if _PHRASE.match(cand):
                    phrase = cand
                    break
        seen.add(addr.lower())
        out.append({"chain": chain, "addr": addr, "phrase": phrase})
    # bare addresses anywhere else in the text (no label)
    for chain, pat in _SPECS_BOUNDED:
        for addr in re.findall(pat, text):
            if addr.lower() in seen:
                continue
            seen.add(addr.lower())
            out.append({"chain": chain, "addr": addr, "phrase": ""})
    return out


def tokens_of(chain: str, addr: str) -> list:
    """Token holdings for chains that have them (ETH USDT/USDC, TRON TRC-20, SOL SPL)."""
    try:
        if chain == "eth":
            return verify._eth_token_balances(addr)
        if chain == "trx":
            return verify._trx_tokens(addr)
        if chain.startswith("sol"):
            return verify._sol_tokens(addr)
    except Exception:  # noqa: BLE001
        pass
    return []


def fmt_tokens(toks: list) -> str:
    out = []
    for sym, amt in toks[:8]:
        a = f"{amt:,.6f}".rstrip("0").rstrip(".")
        out.append(f"{sym} {a}" if a else sym)
    return ", ".join(out)


def verdict(p: dict, toks: list | None = None) -> str:
    if p["balance"] is None and not toks:
        return "unknown"
    if (p["balance"] or 0) > 0 or toks:
        return "LIVE"
    if p["received"] or p["tx"]:
        return "used"
    return "dead"


_ORDER = {"LIVE": 0, "used": 1, "unknown": 2, "dead": 3}


def check_one(it: dict) -> dict:
    """Probe one address: native balance + tokens + verdict + detail line."""
    p = verify.probe(it["chain"], it["addr"])
    toks = tokens_of(it["chain"], it["addr"])
    detail = verify.fmt_probe(it["chain"], p)
    if toks:
        detail += "  | tokens: " + fmt_tokens(toks)
    if p.get("info") and "[" not in detail:      # owner / permission tag
        ch = it["chain"]
        tag = (eligibility.sol(p["info"]) if ch.startswith("sol")
               else eligibility.xrp(p["info"]) if ch == "xrp"
               else eligibility.trx(p["info"]) if ch == "trx" else "")
        if tag:
            detail += f"  [{tag}]"
    return {**it, "p": p, "tokens": toks, "verdict": verdict(p, toks), "detail": detail}


def check(text: str, pause: float = 0.15) -> list[dict]:
    rows = []
    for it in extract(text):
        rows.append(check_one(it))
        if pause:
            time.sleep(pause)
    # explorers throttle bursts: give the "unreachable" ones one more go
    for r in rows:
        if r["verdict"] == "unknown":
            time.sleep(2.0)
            p = verify.probe(r["chain"], r["addr"])
            toks = r.get("tokens") or tokens_of(r["chain"], r["addr"])
            if p["balance"] is not None or toks:
                r["p"], r["tokens"], r["verdict"] = p, toks, verdict(p, toks)
                detail = verify.fmt_probe(r["chain"], p)
                if toks:
                    detail += "  | tokens: " + fmt_tokens(toks)
                r["detail"] = detail
    rows.sort(key=lambda r: (_ORDER[r["verdict"]], r["chain"]))
    return rows


def render(rows: list[dict]) -> str:
    counts = {k: sum(1 for r in rows if r["verdict"] == k) for k in ("LIVE", "used", "unknown", "dead")}
    lines = [f"checked {len(rows)} unique addresses — LIVE {counts['LIVE']} | "
             f"used(empty) {counts['used']} | unknown {counts['unknown']} | "
             f"never funded {counts['dead']}", ""]
    for r in rows:
        phrase = (" | " + r["phrase"]) if r["phrase"] else ""
        lines.append(f"{r['verdict']:7} {r['chain']:6} {r['addr']}  {r['detail']}{phrase}")
    return "\n".join(lines)


def save_report(rows: list[dict]) -> str:
    """Write runtime/check_report.txt + .json, return the report text."""
    report = render(rows)
    os.makedirs(RUNTIME, exist_ok=True)
    with open(os.path.join(RUNTIME, "check_report.txt"), "w", encoding="utf-8") as fh:
        fh.write(report + "\n")
    with open(os.path.join(RUNTIME, "check_report.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1)
    return report


def check_text(text: str, pause: float = 0.1, quiet: bool = False) -> list[dict]:
    rows = check(text, pause=pause)
    report = save_report(rows)
    if not quiet:
        print(report)
    return rows
