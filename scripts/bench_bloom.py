import sys, time
import numpy as np
sys.path.insert(0, "src")
from seedhunter.bloom import Bloom

p = "data/filters/btc_funded.npy"
a = Bloom.load(p)
words = np.load(p)
b = Bloom(a.n_bits, a.k, words)
b.count = a.count
addrs = [f"bc1qtest{i:028d}" for i in range(20000)]
for name, bl in (("mmap", a), ("ram", b)):
    t = time.time()
    n = sum(1 for ad in addrs if ad in bl)
    print(name, round(time.time() - t, 3), "sec for 20k, hits", n)
