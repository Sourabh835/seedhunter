"""seedhunter.notify — Telegram and/or Discord alerts, with a local log fallback.

Configure any of these (they can all be set at once):
    TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID
    DISCORD_WEBHOOK_URL                      (channel webhook, zero setup)
    DISCORD_BOT_TOKEN [+ DISCORD_CHANNEL_ID] (bot token; channel auto-discovered)

Every message is also appended to $SEEDHUNTER_RUNTIME/alerts.log, so nothing is
lost even when no channel is configured.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RUNTIME = os.environ.get("SEEDHUNTER_RUNTIME") or os.path.join(BASE, "runtime")
LOG = os.path.join(RUNTIME, "alerts.log")
API = "https://discord.com/api/v10"


def _log(text: str) -> None:
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {text}\n")
    except OSError:
        pass  # read-only hosts (Kaggle input): channel delivery still happens


def _post_json(url: str, payload: dict, headers: dict | None = None, timeout: int = 20):
    body = json.dumps(payload).encode()
    h = {"Content-Type": "application/json", "User-Agent": "seedhunter/1.0"}
    h.update(headers or {})
    req = urllib.request.Request(url, body, h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        return r.status, (json.loads(raw) if raw else {})


def _get_json(url: str, headers: dict, timeout: int = 20):
    req = urllib.request.Request(url, headers={"User-Agent": "seedhunter/1.0", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


# --------------------------------------------------------------- telegram

def _telegram(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TG_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID") or os.environ.get("TG_CHAT")
    if not (token and chat_id):
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text[:4000],
                                   "disable_web_page_preview": "true"}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data), timeout=20) as r:
            return bool(json.load(r).get("ok"))
    except Exception:
        return False


# ---------------------------------------------------------------- discord

def _d_token() -> str | None:
    return os.environ.get("DISCORD_BOT_TOKEN") or os.environ.get("DISCORD_TOKEN")


def _d_headers() -> dict:
    return {"Authorization": f"Bot {_d_token()}"}


def discord_channel() -> str | None:
    """Resolve a channel id: explicit env wins, else the bot's first text channel."""
    cid = os.environ.get("DISCORD_CHANNEL_ID")
    if cid:
        return cid
    if not _d_token():
        return None
    try:
        for guild in _get_json(f"{API}/users/@me/guilds", _d_headers()):
            chans = _get_json(f"{API}/guilds/{guild['id']}/channels", _d_headers())
            for ch in chans:
                if ch.get("type") in (0, 5):  # text / announcement
                    os.environ["DISCORD_CHANNEL_ID"] = ch["id"]
                    return ch["id"]
    except Exception:
        return None
    return None


def _discord(text: str) -> bool:
    hook = os.environ.get("DISCORD_WEBHOOK_URL")
    if hook:
        try:
            status, _ = _post_json(hook, {"content": text[:1900]})
            return status in (200, 204)
        except Exception:
            return False
    cid = discord_channel()
    if not cid:
        return False
    try:
        status, _ = _post_json(f"{API}/channels/{cid}/messages",
                               {"content": text[:1900]}, _d_headers())
        return status in (200, 201)
    except Exception:
        return False


# ------------------------------------------------------------------- api

def channels() -> list[str]:
    out = []
    if os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TG_TOKEN"):
        out.append("telegram")
    if os.environ.get("DISCORD_WEBHOOK_URL"):
        out.append("discord-webhook")
    elif _d_token():
        out.append("discord-bot")
    return out


def send(text: str) -> dict:
    """Returns {'log': True, 'telegram': bool, 'discord': bool}."""
    _log(text)
    return {"log": True, "telegram": _telegram(text), "discord": _discord(text)}
