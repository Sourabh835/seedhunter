"""seedhunter.generators — all candidate sources, ranked by expected value.

Every generator yields `(indices: tuple[int, ...], source: str, score: float)`.
Scores are the search ORDER: high scores are exhausted, the tail is sampled.
The ranking is the "AI" part that matters — not random generation, which cannot
beat 2^128 on its own.

Sources are rated by how a HUMAN actually produces a mnemonic, in order:
  near-miss mutation > public mining > permutations > human word repair >
  quotes > scripture > breach passwords > lyrics > LLM > markov > patterns
"""
from __future__ import annotations
from . import net

import bisect
import itertools
import os
import random
import re
import sys
from collections import Counter, defaultdict
from typing import Iterable, Iterator

from . import core

WORD = "bip39"
WL = core.wordlist(WORD)
MAP = core.surface_map(WORD)

SOURCE_SCORE = {
    "weak": 0.97,
    "mutation": 0.95,
    "mining": 0.90,
    "permutation": 0.85,
    "repair": 0.75,
    "quote": 0.70,
    "scripture": 0.70,
    "breach": 0.60,
    "llm": 0.60,
    "lyrics": 0.55,
    "markov": 0.40,
    "pattern": 0.35,
}

# words a human swaps in for one they cannot spell
SYNONYMS = {
    "abandon": ["leave", "desert", "forget"], "achieve": ["win", "earn", "gain"],
    "afraid": ["fear", "scared"], "animal": ["pet", "beast"], "beach": ["shore", "sand"],
    "beauty": ["pretty", "lovely"], "begin": ["start", "open"], "brave": ["bold", "strong"],
    "bright": ["light", "shine"], "buy": ["purchase", "shop"], "calm": ["quiet", "peace"],
    "cat": ["kitty", "kitten"], "chair": ["seat", "bench"], "child": ["kid", "boy", "girl"],
    "city": ["town", "urban"], "clean": ["pure", "tidy"], "cold": ["cool", "ice"],
    "cry": ["weep", "tears"], "dark": ["night", "black"], "day": ["sun", "noon"],
    "dream": ["sleep", "hope"], "easy": ["simple", "plain"], "end": ["finish", "close"],
    "enemy": ["foe", "rival"], "evening": ["dusk", "sunset"], "family": ["home", "kin"],
    "fast": ["quick", "rapid"], "fear": ["afraid", "dread"], "fire": ["flame", "burn"],
    "flower": ["rose", "bloom"], "food": ["meal", "eat"], "friend": ["pal", "buddy"],
    "garden": ["yard", "plant"], "gift": ["present", "give"], "gold": ["yellow", "treasure"],
    "good": ["nice", "fine"], "grow": ["rise", "plant"], "happy": ["glad", "joy"],
    "hard": ["solid", "tough"], "heart": ["love", "soul"], "help": ["aid", "assist"],
    "home": ["house", "family"], "hope": ["wish", "dream"], "hot": ["warm", "heat"],
    "house": ["home", "roof"], "idea": ["plan", "thought"], "journey": ["trip", "travel"],
    "joy": ["happy", "smile"], "king": ["queen", "royal"], "know": ["learn", "think"],
    "laugh": ["smile", "joy"], "learn": ["study", "know"], "light": ["bright", "lamp"],
    "love": ["heart", "dear"], "money": ["cash", "coin"], "moon": ["night", "star"],
    "morning": ["dawn", "sun"], "mountain": ["hill", "peak"], "music": ["song", "sound"],
    "night": ["dark", "moon"], "ocean": ["sea", "wave"], "old": ["ancient", "aged"],
    "peace": ["calm", "quiet"], "rain": ["storm", "water"], "red": ["fire", "blood"],
    "river": ["stream", "water"], "road": ["path", "street"], "sad": ["cry", "tears"],
    "sea": ["ocean", "wave"], "see": ["look", "watch"], "sing": ["song", "music"],
    "sky": ["cloud", "blue"], "sleep": ["dream", "rest"], "slow": ["lazy", "late"],
    "smile": ["laugh", "happy"], "snow": ["ice", "winter"], "song": ["music", "sing"],
    "star": ["sky", "moon"], "stone": ["rock", "hard"], "strong": ["brave", "hard"],
    "sun": ["light", "day"], "sweet": ["sugar", "honey"], "teach": ["learn", "school"],
    "think": ["know", "idea"], "tree": ["wood", "forest"], "walk": ["step", "road"],
    "warm": ["hot", "heat"], "water": ["rain", "river"], "win": ["achieve", "prize"],
    "wind": ["storm", "air"], "winter": ["snow", "cold"], "woman": ["lady", "girl"],
    "wood": ["tree", "forest"], "word": ["talk", "say"], "work": ["job", "labor"],
    "world": ["earth", "globe"], "write": ["pen", "paper"], "young": ["new", "fresh"],
}

_PREFIX3: dict[str, list[int]] = defaultdict(list)
for _i, _w in enumerate(WL):
    _PREFIX3[_w[:3]].append(_i)

STOP = set("the a an and or of to in is are was were it its for with on at by from as be "
           "this that these those i you he she we they me my our your his her their".split())


# --------------------------------------------------------------- utilities

_MAPCACHE: dict[str, int | None] = {}
_MISS = object()


def _map_words(text: str, fuzzy: bool = False) -> list[int]:
    out = []
    cache = _MAPCACHE
    for raw in re.findall(r"[A-Za-z]+", text):
        low = raw.lower()
        if low in STOP:
            continue
        key = low if fuzzy else "~" + low
        i = cache.get(key, _MISS)
        if i is _MISS:
            i = core.normalise_word(low, WORD, fuzzy=fuzzy)
            cache[key] = i
        if i is not None:
            out.append(i)
    return out


def _windows(tokens: list[int], size: int = 12, stride: int = 1) -> Iterator[tuple[int, ...]]:
    if len(tokens) < size:
        return
    for s in range(0, len(tokens) - size + 1, stride):
        yield tuple(tokens[s:s + size])


def neighbours(idx: int, limit: int = 24) -> list[int]:
    """Plausible replacements for one word: synonyms first, then spelling siblings."""
    out: list[int] = []
    w = WL[idx]
    for s in SYNONYMS.get(w, ()):
        if s in MAP and MAP[s] != idx:
            out.append(MAP[s])
    for cand in _PREFIX3.get(w[:3], ()):
        if cand != idx and cand not in out:
            out.append(cand)
    if len(out) < limit:
        for i in random.sample(range(2048), 200):
            if i not in out and i != idx:
                out.append(i)
            if len(out) >= limit:
                break
    return out[:limit]


# ------------------------------------------------------------- generators

def _stream(paths: Iterable[str]) -> Iterator[int]:
    """Continuous wordlist-token stream over a corpus.

    Lines are usually shorter than 12 mappable words (most English words are not
    in the 2048-word list), so windows have to run across line boundaries —
    that is exactly what a person building a phrase out of a page does.
    """
    for p in paths:
        with open(p, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                yield from _map_words(line)


def from_text(paths: Iterable[str], source: str, stride: int = 6,
              full_repair: bool = False) -> Iterator[tuple[tuple[int, ...], str, float]]:
    """G2/G3/G8: corpus text -> 12 wordlist tokens, plus 11-word + checksum repair.

    full_repair=True emits all 128 valid final words (used for noisy OCR/text
    where the real 12th word is more likely to be a variant than the next token).
    """
    score = SOURCE_SCORE.get(source, 0.5)
    for p in paths:
        with open(p, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                toks = _map_words(line)
                if len(toks) >= 12:
                    for w in _windows(toks, 12, 1):
                        yield w, source, score + 0.03  # single-line = sharper
                if len(toks) >= 11:
                    for w in _windows(toks, 11, 1):
                        if full_repair:
                            yield from _complete11(list(w), score, source)
                        else:
                            yield tuple(list(w) + [core.repair_last_word(w)]), source, score + 0.04
    toks = list(_stream(paths))
    for w in _windows(toks, 12, stride):
        yield w, source, score
    for w in _windows(toks, 11, stride):
        yield tuple(list(w) + [core.repair_last_word(w)]), source, score + 0.01


def remix(paths: Iterable[str], n: int = 100_000, seed: int | None = None
          ) -> Iterator[tuple[tuple[int, ...], str, float]]:
    """New phrases from old phrases: crossover two seeds, shuffle words, swap in
    random wordlist words, or full-random 11 + valid checksum word."""
    import gzip
    rng = random.Random(seed)
    pool: list[tuple[int, ...]] = []
    for path in paths:
        try:
            opener = gzip.open if str(path).endswith(".gz") else open
            with opener(path, "rt", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    toks = _map_words(line.strip())
                    if len(toks) >= 12:
                        pool.append(tuple(toks[:12]))
        except Exception:  # noqa: BLE001
            continue
    if not pool:
        return
    for _ in range(n):
        r = rng.random()
        if r < 0.50:            # crossover: half of seed A + half of seed B
            a, b = rng.choice(pool), rng.choice(pool)
            k = rng.randint(2, 9)
            prefix = list(a[:k]) + list(b[k:11])
        elif r < 0.85:          # shuffled words of a real seed + 1-3 random swaps
            prefix = list(rng.choice(pool)[:11])
            rng.shuffle(prefix)
            for _ in range(rng.randint(1, 3)):
                prefix[rng.randrange(11)] = rng.randrange(2048)
        else:                   # fully random 11 words (+ checksum word)
            prefix = [rng.randrange(2048) for _ in range(11)]
        last = rng.choice(list(core.valid_last_words(prefix)))
        yield tuple(prefix + [last]), "remix", 0.55


def from_words_file(path: str) -> Iterator[tuple[tuple[int, ...], str, float]]:
    """G7: raw human text (OCR, notes, chat logs) -> repaired phrases."""
    return from_text([path], "repair", full_repair=True)


def from_phrase(phrase: str, source: str = "seed") -> tuple[int, ...] | None:
    toks = _map_words(phrase)
    if len(toks) != 12:
        return None
    return tuple(toks)


COMMON = ("time year people way day man thing woman life child world school state "
          "family student group country problem hand part place case week company "
          "system program question work night point home water room mother area money "
          "story fact month right book eye job word business issue side kind head house "
          "service friend father power hour game line end member law car city community "
          "name team minute idea kid body information back parent face level office door").split()


def _complete11(prefix: list[int], score: float, source: str):
    for w in core.valid_last_words(prefix):
        yield tuple(prefix + [w]), source, score


def _perms(base: tuple[int, ...], r: int, cap: int, seed: int = 7):
    """All permutations when cheap, otherwise a deterministic sample of `cap`."""
    import math
    import random as _r
    total = math.factorial(len(base)) // math.factorial(len(base) - r)
    if total <= cap * 2:
        yield from itertools.permutations(base, r)
        return
    rng = _r.Random(seed)
    seen = set()
    base_l = list(base)
    while len(seen) < cap:
        rng.shuffle(base_l)
        t = tuple(base_l[:r])
        if t in seen:
            continue
        seen.add(t)
        yield t


def permutations(idxs: Iterable[int], max_k: int = 12, cap: int = 200_000
                 ) -> Iterator[tuple[tuple[int, ...], str, float]]:
    """G6: same word set, unknown order.

    k=12 -> sample of the 12!/16 = 30M valid phrases. k=11 -> 12 slots x 128
    forced last words (1536, exhaustive). k<=10 -> k! orderings, common-word
    padded, single checksum completion.
    """
    base = tuple(sorted(set(idxs)))[:max_k]
    k = len(base)
    if k < 5:
        return
    score = SOURCE_SCORE["permutation"]
    if k == 12:
        for combo in _perms(base, 12, cap):
            yield tuple(combo), "permutation", score
    elif k == 11:
        for gap in range(12):
            for w in core.valid_last_words(base):
                yield tuple(list(base)[:gap] + [w] + list(base)[gap:]), "permutation", score - 0.03
    else:
        pad = [MAP[w] for w in COMMON[: 11 - k] if w in MAP]
        for combo in _perms(base, k, cap):
            prefix = pad + list(combo)
            yield tuple(prefix + [core.repair_last_word(prefix)]), "permutation", score - 0.06


def mutations(idxs: Iterable[int], depth: int = 2, limit_per_depth: int = 20000
              ) -> Iterator[tuple[tuple[int, ...], str, float]]:
    """G1: near-miss search — a human swaps the word they cannot spell.

    1 word: 12 slots x ~24 neighbours = ~288. 2 words: ~1.6e5. Highest EV source.
    """
    base = list(idxs)
    if len(base) != 12:
        return
    score = SOURCE_SCORE["mutation"]
    for pos in range(12):
        for rep in neighbours(base[pos]):
            child = base[:]
            child[pos] = rep
            yield tuple(child), "mutation", score
    if depth >= 2:
        n = 0
        for p1, p2 in itertools.combinations(range(12), 2):
            for r1 in neighbours(base[p1], 12):
                for r2 in neighbours(base[p2], 12):
                    child = base[:]
                    child[p1], child[p2] = r1, r2
                    yield tuple(child), "mutation", score - 0.05
                    n += 1
                    if n >= limit_per_depth:
                        return


def patterns(count_cap: int = 2048) -> Iterator[tuple[tuple[int, ...], str, float]]:
    """G13: structural habits — one word repeated 11x, ascending, sorted, mirror."""
    score = SOURCE_SCORE["pattern"]
    for i in range(count_cap):
        yield (i,) * 11 + (core.repair_last_word((i,) * 11),), "pattern", score
        yield (i,) * 12, "pattern", score
    words = [WL[i] for i in range(12)]
    yield tuple(MAP[w] for w in words), "pattern", score


def from_breach(paths: Iterable[str], min_tokens: int = 1, max_lines: int = 3_000_000,
                markov_n: int = 120_000) -> Iterator[tuple[tuple[int, ...], str, float]]:
    """G4: leaked password lists -> wordlist tokens.

    Passwords are short, so adjacency inside one password is not enough: we take
    the password word-stream as a unigram/bigram prior (markov) AND keep the
    direct windows for multi-word passphrases. max_lines keeps a 14M-line
    RockYou from turning into a 20-minute generation step.
    """
    score = SOURCE_SCORE["breach"]
    for p in paths:
        with open(p, encoding="utf-8", errors="ignore") as fh:
            for n, line in enumerate(fh):
                if n >= max_lines:
                    break
                toks = _map_words(line)
                for w in _windows(toks, 12, 1):
                    yield w, "breach", score
                for w in _windows(toks, 11, 1):
                    yield tuple(list(w) + [core.repair_last_word(w)]), "breach", score + 0.01
    for item in markov(paths, order=1, n=markov_n, max_tokens=min(1_500_000, max_lines)):
        yield item[0], "breach", item[2] - 0.05


def markov(paths: Iterable[str], order: int = 2, n: int = 200_000,
           seed: int = 0, max_tokens: int = 4_000_000) -> Iterator[tuple[tuple[int, ...], str, float]]:
    """G10: word n-gram over a corpus restricted to the wordlist (human-shaped, wide)."""
    rng = random.Random(seed)
    trans: dict[tuple[int, ...], Counter] = defaultdict(Counter)
    uni: Counter = Counter()
    starts: list[tuple[int, ...]] = []
    for p in paths:
        flat: list[int] = []
        with open(p, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                flat.extend(_map_words(line))
                if len(flat) >= max_tokens:
                    break
        if len(flat) < order + 1:
            continue
        uni.update(flat)
        for pos in range(len(flat) - order):
            starts.append(tuple(flat[pos:pos + order]))
            trans[tuple(flat[pos:pos + order])][flat[pos + order]] += 1
    if not trans or not uni:
        return
    vocab, vweights = list(uni), list(uni.values())
    cum: list[int] = []
    acc = 0
    for w in vweights:
        acc += w
        cum.append(acc)
    score = SOURCE_SCORE["markov"]
    eps = 0.12  # exploration: without this a small corpus collapses to one phrase
    for _ in range(n):
        seq = list(rng.choice(starts))
        while len(seq) < 11:
            nxt = trans.get(tuple(seq[-order:]))
            if nxt and rng.random() > eps:
                pool = list(nxt)
                seq.append(rng.choices(pool, list(nxt.values()))[0])
            else:
                # bisect on precomputed cum_weights: O(log n) instead of O(n),
                # which is the difference between 125/s and 5000/s on RockYou.
                seq.append(vocab[bisect.bisect_right(cum, rng.random() * acc)])
        seq = seq[:11]
        yield tuple(seq + [core.repair_last_word(seq)]), "markov", score


def llm_phrases(n: int = 200, model: str = "deepseek-chat") -> Iterator[tuple[tuple[int, ...], str, float]]:
    """G9: LLM drafts phrases, then everything is mapped onto the wordlist.

    AI cannot beat 2^128, but it produces human-shaped sentences. Output is
    low-diversity on its own -> always mixed with corpus sources.
    """
    import json
    import urllib.request

    key = os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not key:
        return
    base = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1/chat/completions")
    prompt = (
        "Write {n} short English sentences of 12 words each, the kind a non-technical person "
        "would invent as a crypto wallet recovery phrase: everyday nouns, verbs, weather, family, "
        "places, animals, food. Use simple common English words only. One sentence per line, "
        "no numbering, no punctuation."
    ).format(n=n)
    body = json.dumps({"model": model, "temperature": 1.1, "n": 1,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(base, body, {"Content-Type": "application/json",
                                              "Authorization": f"Bearer {key}"})
    try:
        with net.urlopen(req, timeout=180) as r:
            text = json.load(r)["choices"][0]["message"]["content"]
    except Exception as exc:  # pragma: no cover - network
        print(f"llm: {exc}", file=sys.stderr)
        return
    score = SOURCE_SCORE["llm"]
    for line in text.splitlines():
        toks = _map_words(line)
        if len(toks) >= 12:
            yield tuple(toks[:12]), "llm", score
        elif len(toks) == 11:
            yield tuple(toks + [core.repair_last_word(toks)]), "llm", score


GENERATORS = {
    "text": from_text, "repair": from_words_file, "permutation": permutations,
    "mutation": mutations, "pattern": patterns, "breach": from_breach,
    "markov": markov, "llm": llm_phrases,
}


def weak_phrases(path: str):
    """Known weak / breached / test-vector mnemonics — highest hit expectation."""
    score = SOURCE_SCORE.get("weak", 0.95)
    try:
        if path.endswith(".gz"):
            import gzip
            text = gzip.open(path, "rt", encoding="utf-8", errors="ignore").read()
        else:
            text = open(path, encoding="utf-8", errors="ignore").read()
    except OSError:
        return
    for line in text.splitlines():
        toks = _map_words(line)
        if len(toks) == 12:
            yield tuple(toks), "weak", score
