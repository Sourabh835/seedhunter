"""seedhunter.vault — wallet vault/keystore password recovery (G12).

A vault file + forgotten password is a much cheaper target than a forgotten
phrase: the search space is a human password (dictionary-scale), and success
yields the full seed. MetaMask v3 = PBKDF2-SHA256 10k + AES-256-GCM.

hashcat -m 26600 is used when available for the search; the decrypt path here
is pure Python so the result is verifiable without it.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys

from Crypto.Cipher import AES


def load_vault(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        v = json.load(fh)
    if "crypto" not in v and "Crypto" in v:
        v["crypto"] = v["Crypto"]
    return v


def _kdf(vault: dict, password: str) -> bytes:
    c = vault["crypto"]
    kdf = c.get("kdf", "pbkdf2")
    salt = bytes.fromhex(c["kdfparams"]["salt"])
    if kdf == "pbkdf2":
        p = c["kdfparams"]
        return hashlib.pbkdf2_hmac("sha256", password.encode(), salt,
                                   int(p["c"]), int(p["dklen"]))
    from Crypto.Protocol.KDF import scrypt
    p = c["kdfparams"]
    return scrypt(password.encode(), salt, int(p["dklen"]), int(p["N"]),
                  int(p["r"]), int(p["p"]))


def decrypt(vault: dict, password: str) -> str | None:
    """Returns the mnemonic (or private key) or None if the password is wrong."""
    c = vault["crypto"]
    key = _kdf(vault, password)
    iv = bytes.fromhex(c["cipherparams"]["iv"])
    ct = bytes.fromhex(c["ciphertext"])
    mac = bytes.fromhex(c["mac"])
    try:
        cipher = AES.new(key, AES.MODE_GCM, nonce=iv, mac_len=len(mac))
        plain = cipher.decrypt_and_verify(ct, mac)
    except Exception:
        return None
    obj = json.loads(plain.decode("utf-8", "ignore"))
    return obj.get("mnemonic") or obj.get("privateKey") or obj.get("seed")


def crack_dictionary(path: str, words: list[str], limit: int = 2_000_000) -> str | None:
    vault = load_vault(path)
    for i, pw in enumerate(words):
        if i >= limit:
            break
        got = decrypt(vault, pw.strip())
        if got:
            return got
    return None


def crack_hashcat(path: str, wordlist: str, rules: str | None = None,
                  timeout: int = 3600) -> str | None:
    """Delegates the *search* to hashcat (-m 26600 = MetaMask), then verifies here."""
    exe = shutil.which("hashcat")
    if not exe:
        return None
    out = os.path.join("runtime", "hashcat.potfile")
    cmd = [exe, "-m", "26600", path, wordlist, "--potfile-path", out,
           "--quiet", "--status", "--status-timer", "20"]
    if rules and os.path.exists(rules):
        cmd += ["-r", rules]
    try:
        subprocess.run(cmd, timeout=timeout, check=False)
    except Exception as exc:
        print(f"hashcat: {exc}", file=sys.stderr)
        return None
    if not os.path.exists(out):
        return None
    with open(out, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            pw = line.rsplit(":", 1)[-1].strip()
            got = decrypt(load_vault(path), pw)
            if got:
                return got
    return None
