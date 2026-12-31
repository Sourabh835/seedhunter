"""seedhunter.seeds — leak harvesting: text -> valid BIP39 mnemonics -> balances.

Stealer-log dumps, GitHub commits, paste sites and Telegram exports all contain
seed phrases written as 12 (or 24) plain wordlist words. This module pulls them
out of arbitrary text, keeps only real BIP39 phrases (checksum valid), drops the
well-known test vectors (fake/demo data that every repo repeats), and can check
the derived addresses on-chain.

    python -m seedhunter.cli harvest --file logs.txt
    python scripts/harvest_seeds.py logs.txt
"""
from __future__ import annotations

import json
import os
import re
import time

from . import core, verify

_WL = core.wordlist("bip39")
_WSET = set(_WL)
_IDX = {w: i for i, w in enumerate(_WL)}
_WORD_RE = re.compile(r"[a-z]+")

# Trezor / BIP39 spec test vectors + the demo mnemonics that appear in every
# repo and every doc. These are NOT leaked user wallets.
TEST_MNEMONICS = {
    " ".join(["abandon"] * 11 + ["about"]),
    " ".join(["abandon"] * 11 + ["art"]),
    " ".join(["abandon"] * 11 + ["zoo"]),
    " ".join(["zoo"] * 11 + ["wrong"]),
    " ".join(["letter"] * 23 + ["art"]),
    "legal winner thank year wave sausage worth useful legal winner thank yellow",
    "letter advice cage absurd amount doctor acoustic avoid letter advice cage above",
    "zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo vote",
    "void come effort suffer camp survey warrior heavy shoot primary clutch crush open amazing screen patrol group space point ten exist slush involve unfold",
    "abandon amount liar amount expire adjust cage candy arch gather drum buyer",
    "cat swing flag economy stadium alone churn speed unique patch report train",
    "gravity machine north sort system female filter attitude volume fold club stay feature office ecology stable narrow fog",
    "hamster diagram private dutch cause delay private meat slide toddler razor book happy fancy gospel tennis maple dilemma loan word shrug inflict delay length",
    "panda eyebrow bullet gorilla call smoke muffin taste mesh discover soft ostrich alcohol speed nation flash devote level hobby quick inner drive ghost inside",
}
_TEST_WORDS = ("test", "tests", "testing", "demo", "example", "sample", "fake", "dummy",
               "placeholder", "changeme")


def _is_test_phrase(words: list[str], phrase: str) -> bool:
    if phrase in TEST_MNEMONICS:
        return True
    if len(set(words)) == 1:          # "tree tree tree ..."
        return True
    if any(w in _TEST_WORDS for w in words):
        return True
    # "abandon abandon ... about/art/zoo" and other spec families
    if words.count(words[0]) >= 9 and words[0] in ("abandon", "zoo", "letter", "legal",
                                                   "all", "void", "cat", "hamster", "panda"):
        return True
    return False


def extract(text: str, include_tests: bool = False) -> list[dict]:
    """Find every checksum-valid 12/24-word BIP39 phrase in free text.

    Per line: split into runs of consecutive wordlist words (a non-wordlist word
    such as "the" always breaks a run), then walk each run greedily - a valid
    24-word phrase first, else a valid 12-word one - and jump past it so a
    single written phrase cannot produce a dozen shifted copies.
    """
    out: list[dict] = []
    seen: set[str] = set()
    for line in text.splitlines():
        toks = _WORD_RE.findall(line.lower())
        i, n = 0, len(toks)
        while i < n:
            if toks[i] not in _WSET:
                i += 1
                continue
            j = i
            while j < n and toks[j] in _WSET:
                j += 1
            run = toks[i:j]
            i = j
            k = 0
            while k < len(run):
                hit = None
                if k + 24 <= len(run) and core.checksum_ok([_IDX[w] for w in run[k:k + 24]]):
                    hit = (24, run[k:k + 24])
                elif k + 12 <= len(run) and core.checksum_ok([_IDX[w] for w in run[k:k + 12]]):
                    hit = (12, run[k:k + 12])
                if not hit:
                    k += 1
                    continue
                size, words = hit
                phrase = " ".join(words)
                if phrase not in seen:
                    seen.add(phrase)
                    is_test = _is_test_phrase(words, phrase)
                    if include_tests or not is_test:
                        out.append({"phrase": phrase, "words": size, "test": is_test})
                k += size
    return out


def check(phrases, chains=None, accounts=(0,), filters=None) -> list[dict]:
    """Balance-check derived addresses. `filters` = {'eth': Bloom, 'ltc': Bloom, ...}.

    With filters loaded, a non-member is skipped in microseconds - probe only
    when the address is a member (or when the chain has no filter yet, e.g.
    trx/xrp/sol). Returns only addresses with funds or a tx history.
    """
    chains = chains or DEFAULT_CHAINS
    rows: list[dict] = []
    for item in phrases:
        phrase = item["phrase"] if isinstance(item, dict) else str(item)
        for d in derive(phrase, chains=chains, accounts=accounts):
            fam = "ltc" if d["chain"].startswith("ltc") else "btc" if d["chain"].startswith("btc") else d["chain"]
            bl = (filters or {}).get(fam)
            if bl is not None and d["address"] not in bl:
                continue
            p = verify.probe(d["chain"], d["address"])
            if (p["balance"] or 0) > 0 or p["received"] or p["tx"]:
                rows.append({"phrase": phrase, "chain": d["chain"], "account": d["account"],
                             "address": d["address"], **p,
                             "live": bool((p["balance"] or 0) > 0)})
    return rows


# ------------------------------------------------------------- balances

DEFAULT_CHAINS = ("eth", "btc84", "btc44", "btc49", "ltc84", "ltc44", "ltc49",
                  "doge", "trx", "xrp", "sol", "sol_legacy", "sol_acc1")


def _with_account(path: core.Path, acc: int) -> core.Path:
    steps = list(path.steps)
    idx, hard = steps[-1]
    steps[-1] = (acc, hard)
    raw = "m/" + "/".join(f"{i}'" if h else str(i) for i, h in steps)
    return core.Path(raw)


def derive(phrase: str, chains=DEFAULT_CHAINS, accounts=(0,)) -> list[dict]:
    """phrase -> [(chain, account, address)] for the given account indexes."""
    seed = core.to_seed(phrase)
    names = {c.name: c for c in core.chain_set("all")}
    out = []
    for name in chains:
        base = names.get(name)
        if base is None:
            continue
        for acc in accounts:
            ch = base if acc == 0 else core.Chain(
                base.name, base.kind, _with_account(base.path, acc), base.hrp, base.version)
            out.append({"chain": name, "account": acc, "address": ch.address(ch.priv(seed))})
    return out
