import sqlite3
db = sqlite3.connect("runtime/z.db")
for r in db.execute("select source, count(*) c from cand group by 1 order by c desc limit 12"):
    print(r)