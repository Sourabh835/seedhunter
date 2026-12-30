import sys, time, random
sys.path.insert(0, "src")
from seedhunter import core
from seedhunter.bloom import Bloom

b = Bloom.load("data/filters/btc_funded.npy")
chains = core.chain_set("deep")
W = core.wordlist()
rng = random.Random(1)
ph = []
while len(ph) < 500:
    idx = [rng.randrange(2048) for _ in range(11)]
    for p in __import__("seedhunter.generators", fromlist=["x"])._complete11(idx, 0.0, "t"):
        ph.append(" ".join(W[i] for i in p[0]))
        break

t0 = time.time()
seeds = [core.to_seed(p) for p in ph]
t1 = time.time()
n = 0
for s in seeds:
    for ch in chains:
        a = ch.address(core.derive_priv(s, ch.path))
        n += 1
        a in b
t2 = time.time()
print("phrases", len(ph), "pbkdf2", round(t1 - t0, 3), "derive+bloom", round(t2 - t1, 3))
print("ms/phrase pbkdf2", round((t1 - t0) / len(ph) * 1000, 2),
      "derive", round((t2 - t1) / len(ph) * 1000, 2))
