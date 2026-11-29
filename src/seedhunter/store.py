"""seedhunter.store — SQLite candidate queue (dedupe, shard, resume)."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import struct
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS cand(
  id INTEGER PRIMARY KEY, h BLOB UNIQUE, w BLOB NOT NULL,
  source TEXT NOT NULL, score REAL NOT NULL, status INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS cand_pick ON cand(status, score DESC);
CREATE TABLE IF NOT EXISTS hits(
  id INTEGER PRIMARY KEY, w BLOB NOT NULL, phrase TEXT NOT NULL, chain TEXT NOT NULL,
  addr TEXT NOT NULL, balance TEXT, tokens TEXT, source TEXT, ts TEXT,
  UNIQUE(chain, addr));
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
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.db.executescript(SCHEMA)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")

    # ---- write ------------------------------------------------------
    def add_many(self, items, chunk: int = 2000) -> int:
        rows, added = [], 0
        for idxs, source, score in items:
            b = pack(idxs)
            rows.append((hashlib.blake2b(b, digest_size=16).digest(), b, source, float(score)))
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
                "INSERT OR IGNORE INTO cand(h,w,source,score) VALUES(?,?,?,?)",
                [(h, w, s, sc) for h, w, s, sc in rows])
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise
        return self.db.total_changes - before

    def pick(self, n: int) -> list[tuple[int, bytes, str]]:
        cur = self.db.execute(
            "SELECT id,w,source FROM cand WHERE status=0 ORDER BY score DESC, id LIMIT ?", (n,))
        rows = cur.fetchall()
        if rows:
            self.db.executemany("UPDATE cand SET status=2 WHERE id=?", [(r[0],) for r in rows])
        return rows

    def release(self, ids) -> None:
        self.db.executemany("UPDATE cand SET status=0 WHERE id=?", [(i,) for i in ids])

    def mark(self, ids, status: int = 1) -> None:
        self.db.executemany("UPDATE cand SET status=? WHERE id=?", [(status, i) for i in ids])

    def add_hit(self, idxs, phrase: str, chain: str, addr: str, source: str,
                balance: str = "", tokens: str = ""):
        self.db.execute(
            "INSERT OR IGNORE INTO hits(w,phrase,chain,addr,balance,tokens,source,ts) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (pack(idxs), phrase, chain, addr, balance, tokens, source,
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
