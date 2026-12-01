import sqlite3
db = sqlite3.connect("runtime/wr.db")
print(db.execute("select count(*), count(distinct idxs) from cand").fetchone())
print(db.execute("select source, count(*) from cand group by 1").fetchall())
print(db.execute("select * from cand limit 1").fetchone()[1:3])