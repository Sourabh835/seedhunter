# Deploy — zero budget

## Honest throughput statement

The current backend is **CPU-bound**: PBKDF2-HMAC-SHA512(2048) is ~96% of the
cost, measured at ~199 seeds/s per core. A GPU only helps if the derive stage is
a GPU kernel; this repo ships a CPU engine. So:

| host | workers | phrases/s (2 chains) | per day |
|---|---|---|---|
| laptop i5-3320M | 2 | ~270 | ~23M |
| Oracle Cloud Always Free ARM (4 OCPU) | 4 | ~450-550 | ~40-47M |
| Kaggle (4 vCPU, T4 unused by CPU code) | 4 | ~450-550 | ~40-47M |
| + GPU kernel (future / btcrecover adapter) | — | 3-5e5 | 3-4e10 |

The 8-of-12 case (1.1e12 candidates) therefore needs GPU acceleration or months.
The 9-of-12 case (5.4e8) is ~5 hours on the free ARM box. Plan around that.

## 1. Control plane — Oracle Cloud Always Free (ARM, forever free)

```bash
sudo apt update && sudo apt install -y python3-pip git
pip3 install --user coincurve pycryptodome numpy
git clone <your repo> ~/wallet-brute && cd ~/wallet-brute
export PYTHONPATH=src
bash scripts/build_btc_filter.sh          # 200 GB disk is plenty; ~1.8 GB download
python -m seedhunter.cli init
python -m seedhunter.cli gen --all-text --patterns --breach data/corpus/breach_sample.txt
```

Cron (daily, 6 hours of search, report to Telegram):

```cron
0 2 * * * cd /home/ubuntu/wallet-brute && PYTHONPATH=src TELEGRAM_BOT_TOKEN=xxx TELEGRAM_CHAT_ID=xxx \
  /usr/bin/python3 -m seedhunter.daily --gen --mine --seconds 21600 --workers 4 >> runtime/daily.log 2>&1
```

Everything is resumable: candidates are deduped by hash, progress is a status
column, and a killed run continues where it stopped.

## 2. Worker — Kaggle / Colab (free GPU hours)

No CUDA kernel yet, so use them as **4-vCPU boxes with 30 GB RAM**, which is
where the bloom filter is comfortable and workers scale.

Kaggle: new notebook -> upload this folder as a private Dataset -> paste
`kaggle_worker.py` -> run. Output (`hits.jsonl`, `db`) lands in
`/kaggle/working`, which you can re-upload as the next dataset version.

Colab free: 12h cap, disconnects when idle; keep the tab active and let the
notebook checkpoint every batch (it does, via SQLite).

## 3. Telegram

```bash
export TELEGRAM_BOT_TOKEN=...   # @BotFather
export TELEGRAM_CHAT_ID=...     # your chat id
python -c "from seedhunter import notify; print(notify.send('seedhunter online'))"
```

Without a token everything still works: alerts append to `runtime/alerts.log`.

## 4. Verification is separate on purpose

A bloom hit is a candidate. `cli verify` re-derives the full matrix
(passphrases, accounts 0-5, address 0-5, BTC 44'/49'/84' + ETH) and asks
mempool.space/blockstream (BTC) or Blockchair (ETH, plus ERC-20 balances).
Run it daily; it is cheap and it is what turns a hit into a finding.

## 5. Scaling the derive stage (next step, in order)

1. **btcrecover adapter** — `seedrecover.py --addressdb file` already has an
   OpenCL kernel for seed derivation. Feed it our ranked candidate list in
   shards. ~100x speedup for ~1 day of work.
2. **Own CUDA kernel** — PBKDF2-SHA512 + secp256k1 in one kernel; target 3-5e5/s
   on a T4. Only worth it after (1) is proven on real data.
3. **ETH filter** — Blockchair's ETH address dump now answers **HTTP 402**
   (paid plan) while the BTC one is still free. Until there is a free source,
   blind mode is BTC-only and ETH is covered at *verify* time. To add it later,
   get any list of funded ETH addresses and run:
   `bash scripts/build_filter_generic.sh eth_addrs.txt eth eth_funded 250000000`
   (250M addresses ≈ 900 MB filter — build it on the server, not the laptop).
   Sources to try: Etherscan free-tier API paging, an addresses-with-balance
   dataset from Kaggle/HuggingFace, or a Blockchair paid month.
