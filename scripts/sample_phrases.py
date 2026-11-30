"""Sample real phrases from every generator (for user-facing report)."""
import time
from seedhunter import generators as G

WORDS = G.WL
corpus = ["data/corpus/scripture_bible.txt", "data/corpus/gita.txt",
          "data/corpus/quotes.txt", "data/corpus/words_alpha.txt"]


def show(name, it, n=3, t=2.0):
    out, t0, cnt = [], time.time(), 0
    try:
        for item in it:
            idxs = item[0] if isinstance(item, tuple) else item
            src = item[1] if isinstance(item, tuple) and len(item) > 2 else "-"
            cnt += 1
            if len(out) < n:
                out.append((" ".join(WORDS[i] for i in list(idxs)[:12]), src))
            if time.time() - t0 > t:
                break
    except Exception as e:
        print(f"\n### {name}  ERROR {type(e).__name__}: {e}")
        return
    print(f"\n### {name}  ({cnt / max(time.time() - t0, 1e-9):,.0f}/s)")
    for ph, src in out:
        print(f"   {ph}   [{src}]")


show("G2/G3 from_text (bible/gita/quotes windows)", G.from_text(corpus, "bible"), 3)
show("G5 permutations (reorder 12 known words)", G.permutations(range(100, 130), cap=5000), 3)
show("G6 mutations (swap/typo neighbours)", G.mutations(range(100, 130)), 3)
show("G7 patterns (repeat/template shapes)", G.patterns(), 3)
show("G4 from_breach (rockyou passwords)", G.from_breach(["data/corpus/rockyou.txt"]), 3)
show("G10 markov (human-shaped n-gram)", G.markov(corpus, order=2, n=200000), 3)

# 11-word prefix -> complete with checksum-valid last word
print("\n### from_phrase (given 11 words, find valid 12th)")
base = [i for i in range(200, 211)]
for k, it in enumerate(G._complete11(base, 1.0, "seed")):
    idxs = it[0] if isinstance(it, tuple) else it
    print("   ", " ".join(WORDS[i] for i in list(idxs)[:12]))
    if k >= 2:
        break
