import sys

sys.path.insert(0, "src")
from seedhunter import eligibility as e

SYS = "11111111111111111111111111111111"
# --- SOL
assert e.sol({"owner": SYS, "space": 0}) == "SPENDABLE"
assert e.sol({"owner": SYS, "space": 80}).startswith("DEGRADED(nonce")
assert e.sol({"owner": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "space": 165}).startswith("DEGRADED(SPL")
assert e.sol({"owner": "9G4pPipvCwQkf2X3CtFFJgK88vdN43EoKn7Kf8wxjKa", "space": 0}).startswith("DEGRADED(program")
assert e.sol(None) == "UNKNOWN"
# --- XRP
assert e.xrp({"flags": 0, "regular_key": None}) == "SPENDABLE"
assert e.xrp({"flags": 0x100000, "regular_key": "rM1Chctv7uqcudppW7TmALRKhHoRST9aUv"}).startswith("DEGRADED(master disabled")
assert e.xrp({"flags": 0, "regular_key": "rM1Chctv7uqcudppW7TmALRKhHoRST9aUv"}).startswith("DEGRADED(regular key")
assert e.xrp({"flags": 0x100000, "regular_key": None}).startswith("DEGRADED(master disabled")
assert e.xrp(None) == "UNKNOWN"
# --- UTXO / EVM: key is the only control
assert e.utxo() == "SPENDABLE" and e.evm() == "SPENDABLE"
print("eligibility: all unit cases PASS")
# --- TRON: default permissions = owner key is the address itself
assert e.trx({"address": "T1", "owner_key": "T1", "active_key": "T1"}) == "SPENDABLE"
assert e.trx({"address": "TUEZSd", "owner_key": "TUmdy", "active_key": "TUmdy"}).startswith("DEGRADED(permissions")
print("eligibility trx cases PASS")
