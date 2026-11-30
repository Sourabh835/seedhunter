import os, sys
sys.path.insert(0, "src")
from seedhunter import cli
from seedhunter.store import Store

p = os.environ["LOCALAPPDATA"] + "/Temp/old.db"
for s in ("", "-wal", "-shm"):
    if os.path.exi...[truncated]