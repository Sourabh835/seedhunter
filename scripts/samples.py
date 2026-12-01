import sys, random
sys.path.insert(0, "src")
from seedhunter import generators as G
from seedhunter import core
W = core.wordlist()

def show(tag, items, n=6):
    print("--", tag)
    for p in list(items)[:n]:
        print("   ", " ".join(W[i] for i in p[0]))

F = ["data/corpus/scripture_bible.txt"]
show("scripture-markov", G.markov(F, n=8, seed=11))
show("permutations", G.permutations([7, 99, 1500, 42]))
show("patterns", G.patterns())
rnd = [random.randrange(2048) for _ in range(11)]
show("random11-fallback", G._complete11(rnd, 0.0, "fallback"), 3)