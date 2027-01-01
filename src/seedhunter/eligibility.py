"""eligibility — can the seed key alone move a balance?

A positive balance is not the same as "sweepable".  Some chains let a third
party lock an account without knowing the seed: XRP can disable the master key
and set a regular key; Solana accounts can be owned by a program, be nonce
accounts (80-byte system accounts) or SPL token accounts (the address is then
a token account, not a wallet).  UTXO chains (BTC/LTC/DOGE) and plain EVM EOAs
have no such switch: whoever holds the key controls the coins.

Status strings: "SPENDABLE", "DEGRADED(<reason>)", "UNKNOWN".
"""

SOL_SYSTEM = "11111111111111111111111111111111"
XRP_LSF_DISABLE_MASTER = 0x00100000


def sol(info: dict | None) -> str:
    if not info:
        return "UNKNOWN"
    owner = info.get("owner") or ""
    space = int(info.get("space") or 0)
    if owner == SOL_SYSTEM and space == 0:
        return "SPENDABLE"
    if owner == SOL_SYSTEM and space == 80:
        return "DEGRADED(nonce account - needs its authority)"
    if owner.startswith("Tokenkeg"):
        return "DEGRADED(SPL token account - needs its authority)"
    return f"DEGRADED(program-owned {owner[:8]})"


def xrp(info: dict | None) -> str:
    if not info:
        return "UNKNOWN"
    flags = int(info.get("flags") or 0)
    reg = info.get("regular_key")
    if flags & XRP_LSF_DISABLE_MASTER:
        return "DEGRADED(master disabled" + (f", regular key {reg[:8]}..." if reg else "") + ")"
    if reg:
        return f"DEGRADED(regular key {reg[:8]}... set)"
    return "SPENDABLE"


def trx(info: dict | None) -> str:
    """TRON: permissions can be replaced (owner / active permission keys)."""
    if not info:
        return "UNKNOWN"
    addr = info.get("address")
    if info.get("owner_key") not in (None, addr) or info.get("active_key") not in (None, addr):
        return "DEGRADED(permissions changed - another key signs)"
    if info.get("owner_threshold", 1) > 1 or info.get("owner_n", 1) > 1 \
            or info.get("active_threshold", 1) > 1 or info.get("active_n", 1) > 1:
        return "DEGRADED(multi-sig - more keys required)"
    return "SPENDABLE"


def utxo(_info: dict | None = None) -> str:
    """BTC/LTC/DOGE: the private key is the only control, no lock mechanism."""
    return "SPENDABLE"


def evm(_info: dict | None = None) -> str:
    """Plain EVM EOA: whoever holds the key controls the balance."""
    return "SPENDABLE"
