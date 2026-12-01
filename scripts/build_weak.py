import json, sys
sys.path.insert(0, "src")
from seedhunter import core, generators as G
W = core.wordlist()
v = json.load(open("runtime/vectors.json"))["english"]
out = set()
for row in v:
    m = row[1].split()
    if len(m) == 12:
        out.add(" ".join(m))

# repeat families: same word 11x + checksum word
for i in range(2048):
    for p in G._complete11([i] * 11, 0.0, "weak"):
        out.add(" ".join(W[j] for j in p[0]))

CUR = [
    "test test test test test test test test test test test junk",
    "zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo zoo wrong",
    "legal winner thank year wave sausage worth useful legal winner thank",
    "bitcoin bitcoin bitcoin bitcoin bitcoin bitcoin bitcoin bitcoin bitcoin bitcoin bitcoin",
]

for c in CUR:
    w = [core.normalise_word(x) for x in c.split()][:11]
    if all(x is not None for x in w):
        for p in G._complete11(w, 0.0, "weak"):
            out.add(" ".join(W[j] for j in p[0]))

open("data/corpus/weak_phrases.txt", "w").write("\n".join(sorted(out)) + "\n")
print("weak phrases:", len(out))