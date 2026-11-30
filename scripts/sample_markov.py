import glob, time
from seedhunter import generators as G
from seedhunter import cli

W = G.WL
files = cli.corpus()
nl = [f for f in files if any(k in f.lower() for k in ("scripture", "quotes", "lyrics"))]
print("markov corpus:", [f.split("corpus")[-1] for f in nl])
t0 = time.time(); n = 0; shown = 0
for it in G.markov(nl, order=2, n=100000, seed=12345):
    n += 1
    if shown < 8:
        ph = " ".join(W[i] for i in it[0])
        uniq = len(set(ph.split()))
        print(f"   {ph}   (unique words: {uniq}/12)")
        shown += 1
    if n >= 3000:
        break
print("rate: %.0f/s" % (n / (time.time() - t0)))
