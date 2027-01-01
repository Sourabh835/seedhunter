"""seedhunter.net — urllib helper that survives broken TLS chains.

Some hosts (RDP / datacenter VPS behind a TLS-inspecting proxy) present a
self-signed certificate in the chain, and Python's default context refuses it:
    <urlopen error [SSL: CERTIFICATE_VERIFY_FAILED] ... self-signed certificate>
First we try the normal verified context (correct behaviour everywhere else);
only on a certificate error do we retry once with verification disabled, which
is fine for public blockchain RPCs and the Telegram API.
"""
from __future__ import annotations

import ssl
import urllib.request

_CTX = None


def _ctx():
    global _CTX
    if _CTX is None:
        _CTX = ssl._create_unverified_context()
    return _CTX


def urlopen(req, timeout: int = 20):
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        msg = str(exc).lower()
        if "certificate" not in msg and "ssl" not in msg:
            raise
        return urllib.request.urlopen(req, timeout=timeout, context=_ctx())
