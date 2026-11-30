import os, sys
sys.path.insert(0, "src")
from seedhunter import cli
from seedhunter.store import Store

p = os.environ["LOCALAPPDATA"] + "/Temp/st.db"
for s in ("", "-wal", "-shm"):
    if os.path.exists(p + s):
        os.remove(p + s)
st = Store(p)
for i in range(4):
    n = cli.topup(st, 60000)
    print(f"call {i+1}: added={n:,}  pending={st.counts()['pending']:,}", flush=True)
    st.db.execute("UPDATE cand SET status=1")
    st.db.commit()
print("OK" if n else "STALL")
