import os, sys, time
sys.path.insert(0, "src")
from seedhunter import cli, store

p = os.environ["LOCALAPPDATA"] + "/Temp/tu.db"
for f in (p, p + "-wal", p + "-shm"):
    if os.path.exists(f):
        os.remove(f)
st = store.Store(p)
print("corpus files:", [os.path.basename(f) for f in cli.corpus()])
for i in range(5):
    t = time.time()
    n = cli.topup(st, 400_000, markov_n=100_000)
    print(f"refill {i+1}: added={n:,} pending={st.counts()['pending']:,} in {time.time()-t:.1f}s")
