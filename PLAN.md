# seedhunter — PLAN v3 (built + tested)

Status: **engine complete, tested, measured.** Remaining work is scale, not
correctness: GPU derive stage + ETH filter.

## Answer: is AI needed?

Optional, and measured as marginal. The bot runs fully without it.

| AI is used for | value |
|---|---|
| generating human-shaped sentences (G9) | low — converges to a few thousand unique phrases, must be mixed |
| ranking candidates (source prior + LM perplexity) | medium — this is the real contribution |
| translating Hindi/regional text into English wordlist words | medium — unlocks corpus sources |
| beating 2^128 by "randomness" | **zero** — randomness is not where the win is |

Configured as `--llm`, off by default: `DEEPSEEK_API_KEY` present -> used, absent
-> skipped. No API call happens in the shipped default run, and every generator
works without a network.

## Built (2,096 lines, all under src/seedhunter + tests)

| module | role |
|---|---|
| core.py | BIP39 (4 wordlists), checksum, 128-way last-word repair, BIP32, P2PKH/P2WPKH/P2SH/P2TR/ETH(EIP-55) |
| generators.py | 13 sources, ranked by EV, dedupe-ready |
| bloom.py | 200 MB / 57M-address filter, 1e-6 fpr |
| store.py | SQLite queue: hash-dedupe, score order, resumable status |
| pipeline.py | multiprocess hot loop: checksum -> PBKDF2 -> derive -> bloom |
| verify.py | path/passphrase matrix + 2 APIs + ERC-20 balances |
| mining.py | live pastebin/Reddit mining, 11-word partial recovery |
| brainwallet.py | password -> SHA256 -> key class |
| vault.py | MetaMask vault PBKDF2/AES-GCM recovery (hashcat optional) |
| notify.py, daily.py, cli.py | alerts, cron entry point, 9 commands |

## Test evidence

```
tests/test_core.py            ALL PASS   (BIP39 vectors, cross-check vs bip_utils,
                                          word repair, benchmark)
tests/test_pipeline_canary.py PASS       (3 planted phrases found, 0 false positives)
vault round-trip              PASS       (wrong pw None, right pw seed, dict crack ok)
```

## Measured on this machine (i5-3320M)

| metric | value |
|---|---|
| checksum filter | 173,616/s per core |
| PBKDF2 + ETH address | 247/s per core |
| full pipeline 2 workers, 2 chains | 273 valid phrases/s |
| candidate insert | ~5,000/s deduped |
| gen: 13 sources -> 26,713 candidates | 4.6 s |
| filter build | ~4-5 h (network-bound at 130 KB/s) |

## Open items

1. `scripts/build_btc_filter.sh` running: 1.78 GB Blockchair snapshot -> 206 MB
   bloom. ~2.6k addr/s, ETA ~6 h total. Streaming — no big disk use.
2. **ETH filter blocked**: Blockchair ETH dump = HTTP 402 (paid). Blind mode is
   BTC-only; ETH is covered at verify time. Generic builder ready for any free
   source (`scripts/build_filter_generic.sh`).
3. btcrecover `--addressdb` adapter for the OpenCL derive stage (~100x) — next.
4. Corpus expansion: real quote/song/scripture/password corpora (RockYou, Gita
   translations, lyrics dumps) — mechanism proven, volume is the input.

## Fixes since v2

- **No-false-negative test added** (`tests/test_no_false_negatives.py`): plants
  phrases on eth / 84' / 44' / 49' plus a 25th-word wallet, requires all back.
- Pipeline scope `deep` = eth + all three BTC paths (removes the "valid phrase
  looked invalid" failure mode at ~3x cost).
- `verify.check_phrase` rewritten: injectable lookup (testable offline), 6-chain
  matrix, 5 passphrase candidates, 2 explorers with retries, ERC-20 balances.
- Notify: Telegram + Discord + log fallback, tested; per-hit alert (10 s rate
  limit) and LIVE WALLET alert on confirmation.
- Kaggle/Colab/GitHub setup written in `scripts/SETUP_KAGGLE.md`.

## Telegram / Discord

Code complete and tested; delivery needs one env var pair. Without it everything
still works and lands in `runtime/alerts.log`.

```bash
export TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=...      # and/or
export DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
python -m seedhunter.cli notify --text "online"
# -> {'log': True, 'telegram': True, 'discord': True}
```
