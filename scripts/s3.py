import sys
sys.path.insert(0, "src")
from seedhunter import core
print([n for n in dir(core) if "word" in n.lower()][:10])