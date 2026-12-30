import json, urllib.request, sys
sys.path.insert(0, "src")
from seedhunter.bloom import Bloom


def get(u):
    r = urllib.request.Request(u, headers={"User-Agent": "x"})
    return json.load(urllib.request.urlopen(r, timeout=30))


b = Bloom.load("data/filters/btc_funded.npy")
blocks = get("https://mempool.space/api/v1/blocks")[:2]
addrs = []
for blk in blocks:
    txids = get(f"https://mempool.space/api/block/{blk['id']}/txids")
    for txid in txids[:10]:
        t = get(f"https://mempool.space/api/tx/{txid}")
        for v in t["vout"]:
            a = v.get("scriptpubkey_address")
            if a and v.get("value", 0) > 10000:
                addrs.append(a)
print("sampled:", len(addrs),
      "in filter:", sum(1 for a in addrs if a in b))
print("sample:", addrs[:3])
