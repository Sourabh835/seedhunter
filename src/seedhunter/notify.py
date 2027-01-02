"""seedhunter.notify — Telegram / Discord alerts, with a local log fallback.

Settings are read from (later wins):
    1. data/notify.json          persistent config, written by `cli notify --find-chat`
    2. environment variables     TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID
                                 DISCORD_WEBHOOK_URL / DISCORD_BOT_TOKEN / DISCORD_CHANNEL_ID
Every message is also appended to runtime/alerts.log, so a missing token never
loses a hit.
"""

from __future__ import annotations
from . import net

import json
import os
import time
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RUNTIME = os.environ.get("SEEDHUNTER_RUNTIME") or os.path.join(BASE, "runtime")
LOG = os.path.join(RUNTIME, "alerts.log")
CFG = os.path.join(BASE, "data", "notify.json")

_last: dict[str, float] = {}
_last_hit = 0.0
SEEN_FILE = os.environ.get("SEEDHUNTER_ALERTED") or os.path.join(RUNTIME, "alerted.txt")
DIGEST_FILE = os.path.join(RUNTIME, "locked_digest.txt")
DIGEST_LAST = os.path.join(RUNTIME, "digest_last.txt")
DIGEST_SECS = float(os.environ.get("ALERT_DIGEST_SECS", "900"))
DIGEST_MAX = int(os.environ.get("ALERT_DIGEST_MAX", "12"))


_KNOWN = None


def _known_locked() -> set:
    """Addresses already looked at and known to be locked (weak-corpus hits).
    They are recorded in the DB but never pinged again."""
    global _KNOWN
    if _KNOWN is None:
        path = os.path.join(BASE, "data", "known_locked.txt")
        try:
            _KNOWN = {l.strip() for l in open(path, encoding="utf-8") if l.strip()
                      and not l.startswith("#")}
        except Exception:
            _KNOWN = set()
    return _KNOWN


def _digest_append(line: str) -> None:
    try:
        os.makedirs(RUNTIME, exist_ok=True)
        with open(DIGEST_FILE, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def _digest_flush() -> None:
    """Send one compact message for locked hits (no instant spam per address)."""
    try:
        lines = [l for l in open(DIGEST_FILE, encoding="utf-8").read().split("\n") if l.strip()]
    except Exception:
        return
    if not lines:
        return
    try:
        last = float(open(DIGEST_LAST, encoding="utf-8").read().strip())
    except Exception:
        last = 0.0
    if len(lines) < DIGEST_MAX and time.time() - last < DIGEST_SECS:
        return
    txt = f"LOCKED hits (balance visible, seed cannot move it): {len(lines)}\n" + "\n".join(lines[:20])
    if len(lines) > 20:
        txt += f"\n... +{len(lines) - 20} more"
    send(txt, key="digest")
    try:
        open(DIGEST_FILE, "w", encoding="utf-8").close()
        open(DIGEST_LAST, "w", encoding="utf-8").write(str(time.time()))
    except Exception:
        pass


def _seen(key: str) -> bool:
    """Has this chain:address already been alerted (in any earlier run)?"""
    try:
        with open(SEEN_FILE, encoding="utf-8") as fh:
            return any(line.strip() == key for line in fh)
    except FileNotFoundError:
        return False
    except Exception:
        return False


def _mark_seen(key: str) -> None:
    try:
        os.makedirs(os.path.dirname(SEEN_FILE), exist_ok=True)
        with open(SEEN_FILE, "a", encoding="utf-8") as fh:
            fh.write(key + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- settings

def cfg() -> dict:
    out = {}
    try:
        with open(CFG, encoding="utf-8") as fh:
            out.update(json.load(fh))
    except Exception:
        pass
    for k, env in (("telegram_bot_token", "TELEGRAM_BOT_TOKEN"),
                   ("telegram_chat_id", "TELEGRAM_CHAT_ID"),
                   ("discord_webhook_url", "DISCORD_WEBHOOK_URL"),
                   ("discord_bot_token", "DISCORD_BOT_TOKEN"),
                   ("discord_channel_id", "DISCORD_CHANNEL_ID")):
        v = os.environ.get(env)
        if v:
            out[k] = v.strip()
    return {k: v for k, v in out.items() if v}


def save_cfg(updates: dict) -> None:
    cur = {}
    try:
        with open(CFG, encoding="utf-8") as fh:
            cur = json.load(fh)
    except Exception:
        pass
    cur.update({k: v for k, v in updates.items() if v})
    os.makedirs(os.path.dirname(CFG), exist_ok=True)
    with open(CFG, "w", encoding="utf-8") as fh:
        json.dump(cur, fh, indent=2)


def channels() -> list[str]:
    c = cfg()
    out = []
    if c.get("telegram_bot_token") and c.get("telegram_chat_id"):
        out.append("telegram")
    if c.get("discord_webhook_url") or (c.get("discord_bot_token") and c.get("discord_channel_id")):
        out.append("discord")
    return out


# ---------------------------------------------------------------- helpers

def _log(text: str) -> bool:
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + text.replace("\n", " | ") + "\n")
        return True
    except Exception:
        return False


def _post(url: str, payload: dict) -> tuple[bool, str]:
    try:
        data = json.dumps(payload).encode()
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        with net.urlopen(req, timeout=20) as r:
            return 200 <= r.status < 300, r.read(200).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def _telegram(text: str) -> tuple[bool, str]:
    c = cfg()
    tok, chat = c.get("telegram_bot_token"), c.get("telegram_chat_id")
    if not tok or not chat:
        return False, "missing token/chat_id"
    return _post(f"https://api.telegram.org/bot{tok}/sendMessage",
                 {"chat_id": chat, "text": text, "disable_web_page_preview": True})


def _discord_webhook(text: str) -> tuple[bool, str]:
    url = cfg().get("discord_webhook_url")
    if not url:
        return False, "no webhook"
    return _post(url, {"content": text[:1900]})


def _discord_bot(text: str) -> tuple[bool, str]:
    c = cfg()
    tok, ch = c.get("discord_bot_token"), c.get("discord_channel_id")
    if not tok or not ch:
        return False, "no bot token/channel"
    ok, body = _post(f"https://discord.com/api/v10/channels/{ch}/messages",
                     {"content": text[:1900]})
    if not ok and "401" in body:
        return False, "bad bot token"
    return ok, body


# ---------------------------------------------------------------- telegram discovery

def telegram_updates(token: str | None = None) -> list:
    tok = token or cfg().get("telegram_bot_token")
    if not tok:
        return []
    try:
        with net.urlopen(
                f"https://api.telegram.org/bot{tok}/getUpdates?timeout=1", timeout=25) as r:
            return json.load(r).get("result", [])
    except Exception:
        return []


def find_chat(token: str | None = None) -> tuple[str | None, str | None]:
    """Return (chat_id, from_name) of the most recent message sent to the bot."""
    for upd in reversed(telegram_updates(token)):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if chat.get("id"):
            who = chat.get("username") or chat.get("first_name") or chat.get("title") or "?"
            return str(chat["id"]), who
    return None, None


def discord_channel(token: str | None = None) -> str | None:
    """First text channel of the first guild the bot is in (webhook not needed)."""
    tok = token or cfg().get("discord_bot_token")
    if not tok:
        return None
    try:
        req = urllib.request.Request("https://discord.com/api/v10/users/@me/guilds",
                                     headers={"Authorization": f"Bot {tok}"})
        with net.urlopen(req, timeout=20) as r:
            guilds = json.load(r)
        for g in guilds[:3]:
            req = urllib.request.Request(
                f"https://discord.com/api/v10/guilds/{g['id']}/channels",
                headers={"Authorization": f"Bot {tok}"})
            with net.urlopen(req, timeout=20) as r:
                for ch in json.load(r):
                    if ch.get("type") == 0:
                        return ch["id"]
    except Exception:
        return None
    return None


# ---------------------------------------------------------------- public API

def send(text: str, key: str = "general", min_interval: float = 0.0) -> dict:
    """Send to every configured channel. Returns {channel: ok}."""
    now = time.time()
    if min_interval and now - _last.get(key, 0) < min_interval:
        return {"rate_limited": True}
    _last[key] = now
    res = {"log": _log(text)}
    for ch in channels():
        ok, detail = (_telegram(text) if ch == "telegram"
                      else (_discord_webhook(text) if cfg().get("discord_webhook_url")
                            else _discord_bot(text)))
        res[ch] = ok
        if not ok:
            res[ch + "_error"] = detail[:120]
    return res


def hit(phrase: str, address: str, chain: str, source: str = "", score: float = 0.0,
        balance: str = "", status: str = "", passphrase: str = "") -> dict:
    """BLOOM HIT alert. One message per chain:address, ever.

    Locked wallets (nonce / program-owned / master-key-disabled) are quiet by
    default: they are recorded in notified.txt/DB but not pushed to Telegram.
    Set ALERT_DEGRADED=1 to alert them too. Locked hits are still marked seen,
    so a re-run does not probe them again.
    """
    key = f"{chain}:{address}"
    if _seen(key):
        return {"deduped": True}
    if address in _known_locked():
        _mark_seen(key)
        _log(f"hit (known locked, quiet) {key} | {phrase}")
        return {"known_locked": True, "status": status}
    locked = bool(status) and "SPENDABLE" not in status
    if locked:
        # ALERT_DEGRADED: (default/1) digest every 15 min, 2 = instant each, 0 = quiet
        lvl = (os.environ.get("ALERT_DEGRADED", "1") or "1").strip()
        if lvl == "0":
            _mark_seen(key)
            _log(f"hit (locked, quiet) {key} [{status}] | {phrase}")
            return {"quiet": "locked", "status": status}
        if lvl != "2":
            _digest_append(f"{chain} {address} | {balance} | {status} | {phrase}")
            _mark_seen(key)
            _log(f"hit (locked, digest) {key} [{status}] | {phrase}")
            _digest_flush()
            return {"digest": "locked", "status": status}
    spend = "YES" if status == "SPENDABLE" else ("NO - " + status if status else "UNKNOWN")
    txt = (f"phrase: {phrase}\n"
           + (f"passphrase: {passphrase}\n" if passphrase else "")
           + f"wallet: {chain}: {address}\n"
           f"balance: {(balance or '-').strip()}\n"
           f"spendable: {spend}")
    if source:
        txt += f"\nsource={source}"
    res = send(txt, key="hit", min_interval=0)
    chans = channels()
    delivered = (not chans) or any(res.get(c) for c in chans)
    if chans and not delivered:
        _log(f"!! alert FAILED {key}: {res}")   # do not mark seen -> it retries next run
    if not res.get("rate_limited") and delivered:
        _mark_seen(key)
    return res


def live(phrase: str, chain: str, address: str, balance: str, tokens: str = "") -> dict:
    txt = f"LIVE WALLET\n{phrase}\n{chain}: {address}\nbalance: {balance}"
    if tokens:
        txt += f"\ntokens: {tokens}"
    return send(txt, key="live")
