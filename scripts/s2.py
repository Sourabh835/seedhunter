import sys
sys.path.insert(0, "src")
from seedhunter import generators as G, core
F = ["data/corpus/raw_bible.txt"]
print([n for n in dir(core) if "phrase" in n])