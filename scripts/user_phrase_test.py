import os
from seedhunter import core, pipeline
from seedhunter.bloom import Bloom
from seedhunter.store import Store

PH = "wolf surprise timber net solar group dish coral mouse attend group observe"
DB = "runtime/user_test.db"
FD = "runtime/tf"


def main():
    a = core.phrase_addresses(PH, core.chain_set("both"))
    print("addresses:", a)
    os.makedirs(FD, exist_ok=True)
    filters = {}
    for chain, addr in a.items():
        fam = "eth" if chain == "eth" else "btc"
        if fam in filters:
            continue
        p = os.path.join(FD, fam + ".npy")
        b = Bloom.sized_for(64, 1e-9)
        b.add(addr)
        b.save(p, {"chain": fam, "count": 1})
        filters[fam] = p
    for s in ("", "-wal", "-shm"):
        if os.path.exists(DB + s):
            os.remove(DB + s)
    st = Store(DB)
    idxs = tuple(core.normalise_word(w) for w in PH.split())
    st.add_many([(idxs, "user", 1.0)])
    print("queued:", st.counts())
    res = pipeline.run(DB, filters, scope="both", seconds=25, workers=1)
    print("run:", res)
    print("counts:", st.counts())
    print("hits:", st.all_hits())


if __name__ == "__main__":
    main()
