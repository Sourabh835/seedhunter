import sys
sys.path.insert(0, "src")
from seedhunter import core
L = [l.split() for l in open("data/corpus/weak_phrases.txt").read().split("\n") if l][:400]
ok = 0
for w in L:
    idx = [core.normalise_word(x) for x in w]
    if None not in idx and core.checksum_ok(idx):
        ok += 1
print("sample", len(L), "valid", ok)
print("first:", " ".join(L[0]))