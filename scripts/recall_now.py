import json, urllib.request, sys
sys.path.insert(0, "src")
from seedhunter.bloom import Bloom


def get(u):
    r = urllib.request.Request(u, headers={"User-Agent": "x"})
    return json.load(urllib.request.urlopen(r, timeout=30))


b = Bloom.load("data/filters/btc_funded.npy")
blocks = get("https://mempool.space/api/v1/blocks")[:1]
seen, funded, inf = 0, 0, 0
for blk in blocks:
    for txid in get(f"https://mempool.space/api/block/{blk['id']}/txids")[:40]:
        t = get(f"https://mempool.space/api/tx/{txid}")
        for v in t["vout"]:
            a = v.get("scriptpubkey_address")
            if not a:
                continue
            seen += 1
            try:
                u = get(f"https://mempool.space/api/address/{a}/utxo")
            except Exception:
                continue
            if u:
                funded += 1
                if a in b:
                    inf += 1
print("outputs", seen, "still-funded", funded, "in-filter", inf)
