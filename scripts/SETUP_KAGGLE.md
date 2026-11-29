# Kaggle / Colab par bot chalane ka exact process

Storage ka jawab pehle: **200 GB ki zaroorat nahi hai.**
Filter build *streaming* hai — 1.78 GB ka gz download hota hai, uska data pipe se
guzarta hai, disk pe kuch nahi likhta. Sirf final bloom file **206 MB** disk pe
jaati hai (aur build ke waqt ~250 MB RAM). Laptop pe 5.9 GB free tha, kaam ho gaya.

---

## 0. Sabse tez tareeka (kuch upload nahi karna)

Repo private hai aur filter GitHub Release par hai — bas ye 3 cell chalao:

```python
TOK = "ghp_..."          # GitHub token
!pip -q install coincurve pycryptodome
!git clone https://{TOK}@github.com/Sourabh835/seedhunter.git /content/sh
%cd /content/sh
!mkdir -p data/filters
!curl -sL -H "Authorization: token {TOK}" -o data/filters/btc_funded.npy \
   "https://api.github.com/repos/Sourabh835/seedhunter/releases/assets/809235380"
!curl -sL -H "Authorization: token {TOK}" -o data/filters/btc_funded.npy.json \
   "https://api.github.com/repos/Sourabh835/seedhunter/releases/assets/809236480"
```

---

## 0b. Manual upload (agar upar wala fail ho)

```bash
cd ~/wallet-brute
rm -rf runtime/*.db runtime/*.db-wal runtime/*.db-shm     # DB phir se banega
zip -r seedhunter.zip src data tests scripts kaggle_worker.py \
      requirements.txt README.md PLAN.md -x "data/filters/btc_funded.npy*"
```
Filter (206 MB) alag upload karna hai — Kaggle dataset limit 20 GB hai, par upload
slow hai; 206 MB theek hai.

Do zip banao:
1. `seedhunter_code.zip` — code + wordlists + corpus (chhota, ~200 KB)
2. `btc_funded.npy` + `btc_funded.npy.json` — filter (206 MB)

---

## 1. Kaggle (recommended — 4 vCPU, 30 GB RAM, free)

### File upload kaise kare

1. kaggle.com → sign in → **Datasets** → **New Dataset**
2. `seedhunter_code.zip` drag-drop → title `seedhunter-code` → **Create**
   (Kaggle zip ko khud unzip kar deta hai)
3. Dobara **New Dataset** → `btc_funded.npy` **aur** `btc_funded.npy.json` dono
   upload karo → title `seedhunter-filter` → Create
4. **Code** → **New Notebook**
5. Right sidebar → **Add Input** → dono datasets add karo
   (paths ban jaate hain `/kaggle/input/seedhunter-code/` aur
   `/kaggle/input/seedhunter-filter/`)
6. Right sidebar → **Accelerator** = None (CPU) — code CPU-bound hai, T4 waste hai
7. **Internet** = On (verify step ke liye), **Persistence** = Files

### Notebook cells (copy-paste)

```python
# 1) deps
!pip -q install coincurve pycryptodome

# 2) code + filter ko working dir mein lao (input read-only hota hai)
import shutil, os
shutil.copytree("/kaggle/input/seedhunter-code", "/kaggle/working/sh", dirs_exist_ok=True)
os.makedirs("/kaggle/working/sh/data/filters", exist_ok=True)
for f in ("btc_funded.npy", "btc_funded.npy.json"):
    shutil.copy(f"/kaggle/input/seedhunter-filter/{f}", "/kaggle/working/sh/data/filters/")
os.chdir("/kaggle/working/sh")
print(os.listdir("."))
```

```python
# 3) gate: tests pass hone chahiye, warna run shuru mat karo
!PYTHONPATH=src python tests/test_core.py
!PYTHONPATH=src python tests/test_no_false_negatives.py
```

```python
# 4) queue banao (candidates) — ek baar
!PYTHONPATH=src SEEDHUNTER_DB=/kaggle/working/sh.db python -m seedhunter.cli gen \
   --all-text --patterns --breach data/corpus/breach_sample.txt \
   --markov data/corpus/quotes.txt --markov-n 50000
```

```python
# 5) 8 ghante search (Kaggle GPU session 12 ghante tak)
!PYTHONPATH=src SEEDHUNTER_DB=/kaggle/working/sh.db python kaggle_worker.py \
   --seconds 28000 --workers 4 --db /kaggle/working/sh.db
```

```python
# 6) jo mila wo verify karo (Telegram/Discord par bhi jaayega)
import os
os.environ["TELEGRAM_BOT_TOKEN"] = "PASTE"
os.environ["TELEGRAM_CHAT_ID"]   = "PASTE"
!PYTHONPATH=src SEEDHUNTER_DB=/kaggle/working/sh.db python -m seedhunter.cli verify --limit 20
```

### Session khatam hone par
`/kaggle/working/sh.db` ko **Save Version** se output mein save karo, phir next
session mein usko dataset bana ke wapas add karo — queue wahin se continue hoga
(status column ki wajah se dobara kaam nahi hota).

---

## 2. Colab (backup — 12 ghante, GPU ki zaroorat nahi)

```python
from google.colab import drive
drive.mount('/content/drive')

!unzip -q -o "/content/drive/MyDrive/seedhunter_code.zip" -d /content/sh
!mkdir -p /content/sh/data/filters
!cp "/content/drive/MyDrive/btc_funded.npy"* /content/sh/data/filters/
%cd /content/sh
!pip -q install coincurve pycryptodome
!PYTHONPATH=src python tests/test_core.py
!PYTHONPATH=src SEEDHUNTER_DB=/content/drive/MyDrive/sh.db python -m seedhunter.cli gen --all-text --patterns
!PYTHONPATH=src SEEDHUNTER_DB=/content/drive/MyDrive/sh.db python kaggle_worker.py --seconds 40000 --workers 2 --db /content/drive/MyDrive/sh.db
```

Colab free: 12h cap, ~90 min idle pe disconnect. Tab band mat karo.
DB Drive pe rakho (`/content/drive/...`) taaki session marne pe bhi bacha rahe.

---

## 3. GitHub se (sabse clean, ek baar set karke baar-baar)

```bash
cd ~/wallet-brute
git init -q && git add -A && git commit -qm "seedhunter v1"
gh repo create seedhunter --private --source=. --push
```
Notebook mein:
```python
!pip -q install coincurve pycryptodome
!git clone https://TOKEN@github.com/Sourabh835/seedhunter.git /kaggle/working/sh
```
Filter GitHub pe mat daalo (206 MB) — dataset se lo.

---

## 4. Telegram / Discord setup (ek baar)

**Telegram:** @BotFather → `/newbot` → token milega. Apne bot ko `/start` bhejo,
phir `https://api.telegram.org/bot<TOKEN>/getUpdates` kholo → `chat":{"id":...}`
wahi chat id hai.

**Discord:** Server → Channel → Edit Channel → Integrations → Webhooks → New →
Copy Webhook URL.

Test:
```bash
export TELEGRAM_BOT_TOKEN=...   TELEGRAM_CHAT_ID=...
export DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
python -m seedhunter.cli notify --text "seedhunter online"
```
Output `{'log': True, 'telegram': True, 'discord': True}` aana chahiye.
Ab **har bloom hit** turant jaayega (10s rate-limit), aur **verify hone par
LIVE WALLET** message jayega. Token na ho toh `runtime/alerts.log` mein sab save
hota rahega — data kabhi nahi khota.
