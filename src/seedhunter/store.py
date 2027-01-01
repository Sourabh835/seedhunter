"""seedhunter.store — SQLite candidate queue (dedupe, cursor, resume).

Schema v2 (cursor based): the candidate phrase itself IS the primary key blob
(`h` = 12 x uint16 packed, 24 bytes) and there is no separate `w` copy. Workers
walk a per-source cursor instead of rewriting one row per phrase, so a batch of
N phrases costs 2 statements instead of 2N.
"""
from __future__ import annotations

import os
import sqlite3
import struct
import time

_RAND_CURSOR: dict[str, int] = {}   # per-process random-walk cursor

SCHEMA = """
CREATE TABLE IF NOT EXISTS cand(
  id INTEGER PRIMARY KEY, h BLOB UNIQUE NOT NULL,
  source TEXT NOT NULL, score REAL NOT NULL, status INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS cand_pick ON cand(status, score DESC);
CREATE INDEX IF NOT EXISTS cand_src ON cand(source, status, id);
CREATE TABLE IF NOT EXISTS hits(
  id INTEGER PRIMARY KEY, w BLOB NOT NULL, phrase TEXT NOT NULL, chain TEXT NOT NULL,
  addr TEXT NOT NULL, passphrase TEXT NOT NULL DEFAULT '', balance TEXT, tokens TEXT,
  source TEXT, ts TEXT, UNIQUE(chain, addr, passphrase));
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def pack(idxs) -> bytes:
    return struct.pack(">12H", *[int(i) for i in idxs])


def unpack(blob: bytes) -> tuple[int, ...]:
    return struct.unpack(">12H", blob)


class Store:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path, timeout=60, isolation_level=None)
        self.db.execute("PRAGMA busy_timeout=10000")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self._migrate()

    # ---- migration from schema v1 (had a `w` copy of the phrase) ---------
    def _migrate(self) -> None:
        cols = [r[1] for r in self.db.execute("PRAGMA table_info(cand)")]
        if "w" in cols:
            self.db.executescript("""
                BEGIN;
                CREATE TABLE cand_new(
                  id INTEGER PRIMARY KEY, h BLOB UNIQUE NOT NULL,
                  source TEXT NOT NULL, score REAL NOT NULL, status INTEGER NOT NULL DEFAULT 0);
                INSERT INTO cand_new(h,source,score,status) SELECT w,source,score,status FROM cand;
                DROP TABLE cand;
                ALTER TABLE cand_new RENAME TO cand;
                CREATE INDEX IF NOT EXISTS cand_pick ON cand(status, score DESC);
                CREATE INDEX IF NOT EXISTS cand_src ON cand(source, status, id);
                COMMIT;
            """)
        hcols = [r[1] for r in self.db.execute("PRAGMA table_info(hits)")]
        if "passphrase" not in hcols:
            self.db.executescript("""
                BEGIN;
                CREATE TABLE hits_new(
                  id INTEGER PRIMARY KEY, w BLOB NOT NULL, phrase TEXT NOT NULL, chain TEXT NOT NULL,
                  addr TEXT NOT NULL, passphrase TEXT NOT NULL DEFAULT '', balance TEXT, tokens TEXT,
                  source TEXT, ts TEXT, UNIQUE(chain, addr, passphrase));
                INSERT INTO hits_new(id,w,phrase,chain,addr,balance,tokens,source,ts)
                  SELECT id,w,phrase,chain,addr,balance,tokens,source,ts FROM hits;
                DROP TABLE hits;
                ALTER TABLE hits_new RENAME TO hits;
                COMMIT;
            """)

    # ---- write ------------------------------------------------------
    def add_many(self, items, chunk: int = 2000) -> int:
        rows, added = [], 0
        for idxs, source, score in items:
            b = pack(idxs)
            rows.append((b, source, float(score)))
            if len(rows) >= chunk:
                added += self._flush(rows)
                rows = []
        if rows:
            added += self._flush(rows)
        return added

    def _flush(self, rows) -> int:
        before = self.db.total_changes
        self.db.execute("BEGIN")
        try:
            self.db.executemany(
                "INSERT OR IGNORE INTO cand(h,source,score) VALUES(?,?,?)", rows)
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise
        return self.db.total_changes - before

    def _pick_random(self, n: int) -> list[tuple[int, bytes, str]]:
        """Random-order pick: random start, then walk forward; re-randomise when
        the walk runs out (SEEDHUNTER_SHUFFLE=1). Cheap: rowid scan, no sort."""
        import random as _r
        hi_row = self.db.execute("SELECT MAX(id) FROM cand").fetchone()
        if not hi_row or hi_row[0] is None:
            return []
        hi = hi_row[0]
        # per-process cursor (a shared meta cursor made both workers claim the
        # same rows -> they duplicated each other's work, 2x slower)
        cur = _RAND_CURSOR.get(self.path, 0)
        if cur < 1 or cur > hi:
            cur = _r.randint(1, hi)
        rows = []
        for _ in range(3):
            raw = self.db.execute(
                "SELECT id,h,source,status FROM cand WHERE id>=? ORDER BY id LIMIT ?",
                (cur, n * 4)).fetchall()
            rows = [(r[0], r[1], r[2]) for r in raw if r[3] == 0][:n]
            if rows:
                break
            cur = 1                       # wrapped: continue from the top
        if not rows:
            return []
        self.db.execute("BEGIN IMMEDIATE")
        # rows are the first n pending ids from `cur`, so this range holds
        # exactly them (no orphans) and costs one statement
        self.db.execute("UPDATE cand SET status=2 WHERE id>=? AND id<=? AND status=0",
                        (cur, rows[-1][0]))
        self.db.execute("COMMIT")
        _RAND_CURSOR[self.path] = rows[-1][0] + 1
        return rows

    def pick(self, n: int) -> list[tuple[int, bytes, str]]:
        """Walk one source at a time past a cursor; switch source only when drained.

        Two statements per batch (advance cursor + flag batch), no per-row writes.
        The expensive source scan runs only on a switch, not on every pick.
        """
        if os.environ.get("SEEDHUNTER_SHUFFLE") == "1":
            return self._pick_random(n)
        for _ in range(8):
            sel = ("SELECT id,h,source FROM cand WHERE source=? AND id>? AND status=0 "
                   "ORDER BY id LIMIT ?")
            src = self.get_meta("active_src")
            if src:
                cur = int(self.get_meta("cur:" + src, "0") or 0)
                rows = self.db.execute(sel, (src, cur, n)).fetchall()
                if not rows:  # released rows behind the cursor?
                    rows = self.db.execute(
                        "SELECT id,h,source FROM cand WHERE source=? AND status=0 "
                        "ORDER BY id LIMIT ?", (src, n)).fetchall()
                    cur = 0
                if rows:
                    self._advance(src, cur, rows)
                    return rows
                self.set_meta("active_src", "")  # drained → pick the next source
            nxt = self.db.execute(
                "SELECT source FROM cand WHERE status=0 GROUP BY source "
                "ORDER BY MAX(score) DESC LIMIT 1").fetchone()
            if not nxt:
                return []
            self.set_meta("active_src", nxt[0])
        return []

    def _advance(self, src: str, cur: int, rows) -> None:
        last = rows[-1][0]
        self.db.execute("BEGIN IMMEDIATE")
        self.db.execute("UPDATE cand SET status=2 WHERE source=? AND id>? AND id<=?",
                        (src, cur, last))
        self.db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)",
                        ("cur:" + src, str(last)))
        self.db.execute("COMMIT")

    def release(self, ids) -> None:
        self.db.executemany("UPDATE cand SET status=0 WHERE id=?", [(i,) for i in ids])

    def mark(self, ids, status: int = 1, where_status: int | None = 2) -> None:
        """Bulk status change using the batch id range (one statement, not N)."""
        if not ids:
            return
        lo, hi = min(ids), max(ids)
        if where_status is None:
            self.db.execute("UPDATE cand SET status=? WHERE id>=? AND id<=?",
                            (status, lo, hi))
        else:
            self.db.execute("UPDATE cand SET status=? WHERE id>=? AND id<=? AND status=?",
                            (status, lo, hi, where_status))

    def add_hit(self, idxs, phrase: str, chain: str, addr: str, source: str,
                balance: str = "", tokens: str = "", passphrase: str = ""):
        self.db.execute(
            "INSERT OR IGNORE INTO hits(w,phrase,chain,addr,passphrase,balance,tokens,source,ts) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (pack(idxs), phrase, chain, addr, passphrase, balance, tokens, source,
             time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))

    def set_meta(self, k: str, v: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (k, v))

    def get_meta(self, k: str, default: str = "") -> str:
        row = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return row[0] if row else default

    # ---- read -------------------------------------------------------
    def counts(self) -> dict:
        q = lambda sql: self.db.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "total": q("SELECT COUNT(*) FROM cand"),
            "pending": q("SELECT COUNT(*) FROM cand WHERE status=0"),
            "in_progress": q("SELECT COUNT(*) FROM cand WHERE status=2"),
            "done": q("SELECT COUNT(*) FROM cand WHERE status=1"),
            "hits": q("SELECT COUNT(*) FROM hits"),
            "by_source": dict(self.db.execute(
                "SELECT source, COUNT(*) FROM cand GROUP BY source ORDER BY 2 DESC").fetchall()),
        }

    def pending_hits(self) -> list[tuple]:
        return self.db.execute("SELECT id,phrase,chain,addr,source FROM hits WHERE balance=''").fetchall()

    def all_hits(self) -> list[tuple]:
        return self.db.execute(
            "SELECT phrase,chain,addr,balance,tokens,source,ts FROM hits ORDER BY id DESC").fetchall()
