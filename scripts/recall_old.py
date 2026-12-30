import json, urllib.request, sys
sys.path.insert(0, "src")
from seedhunter.bloom import Bloom


def get(u):
    r = urllib.request.Request(u, headers={"User-Agent": "x"})
    return json.load(urllib.request.urlopen(r, timeout=30))


b = Bloom.load("data/filters/btc_funded.npy")
h = get("https://mempool.space/api/block-height/500000") if False else urllib.request.urlopen(
    urllib.request.Request("https://mempool.space/api/block-height/500000", headers={"User-Agent": "x"}), timeout=30).read().decode().strip()
txs = get(f"https://mempool.space/api/block/{h}/txids")[:8]
still, inb, tested = 0, 0, 0
for txid in txs:
    t = get(f"https://mempool.space/api/tx/{txid}")
    for v in t["vout"][:4]:
        a = v.get("scriptpubkey_address")
        if not a or a in ("", None):
            continue
        tested += 1
        u = get(f"https://mempool.space/api/address/{a}/utxo")
        if u:
            still += 1
            if a in b:
                inb += 1
        if tested >= 25:
            break
    if tested >= 25:
        break
print("tested", tested, "still-funded", still, "in-filter", inb)
