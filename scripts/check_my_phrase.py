import sys
sys.path.insert(0, "src")
from seedhunter import core
from seedhunter.bloom import Bloom

PH = "wolf surprise timber net solar group dish coral mouse attend group observe"
words = PH.split()
idxs = [core.normalise_word(w) wrt for w in words]
print("words", len(words))
print("idxs", idxs)
print("checksum_ok", core.checksum_ok(idxs))
chains = core.chain...[truncated]