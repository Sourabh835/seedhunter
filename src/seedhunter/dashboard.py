"""seedhunter.dashboard — zero-dependency web UI for a running hunt.

    python -m seedhunter.cli dash            # http://127.0.0.1:8000
    python -m seedhunter.cli dash --port 8080 --log runtime/run.log

Stdlib only (http.server + sqlite3), so it works on Colab, Kaggle and a laptop
without installing anything. Auto-refreshes, shows progress, the phrases being
tried right now, search over tried phrases, hits and the log tail.
"""
from __future__ import annotations

import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import core
from .store import Store, unpack

_STATE = {"t": 0.0, "done": 0, "rate": 0.0, "start": time.time()}

CSS = """
body{background:#0f1115;color:#e6e6e6;font:15px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;
     margin:0;padding:24px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;color:#9aa;margin:22px 0 8px}
.wrap{max-width:1100px;margin:auto}
.cards{display:flex;flex-wrap:wrap;gap:12px;margin:16px 0}
.card{background:#171a21;border:1px solid #232733;border-radius:10px;padding:14px 16px;min-width:150px}
.card .k{color:#8b93a7;font-size:12px;text-transform:uppercase;letter-spacing:.5px}
.card .v{font-size:22px;font-weight:600;margin-top:4px}
.bar{height:10px;background:#232733;border-radius:6px;overflow:hidden;margin:10px 0}
.bar>i{display:block;height:100%;background:linear-gradient(90deg,#3fa,#2b8)}
table{border-collapse:collapse;width:100%;font-size:13px}
td,th{border-bottom:1px solid #232733;padding:6px 8px;text-align:left;vertical-align:top}
th{color:#8b93a7;font-weight:500}
.mono{font-family:ui-monospace,Consolas,monospace;font-size:12px;word-break:break-all}
pre{background:#171a21;border:1px solid #232733;border-radius:10px;padding:12px;overflow:auto;
    max-height:300px;font-size:12px}
.hit td{color:#7ee787}
input[type=text]{background:#171a21;border:1px solid #2b3040;color:#e6e6e6;padding:8px 10px;
    border-radius:8px;width:340px}
.badge{display:inline-block;padding:2px 8px;border-radius:20px;background:#1d2b22;color:#7ee787;
       font-size:12px}
a{color:#79c0ff}
"""


def _fmt(n) -> str:
    return f"{n:,}"


def _age(ts: float) -> str:
    s = int(time.time() - ts)
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    return f"{s // 3600}h ago"


def render(db: str, log: str, q: str) -> str:
    st = Store(db)
    c = st.counts()
    done, total = c["done"] + c["hits"], c["total"]
    now = time.time()
    if now - _STATE["t"] > 2:
        rate = (done - _STATE["done"]) / max(now - _STATE["t"], 1e-9) if _STATE["t"] else 0.0
        _STATE.update(t=now, done=done, rate=max(rate, 0.0))
    pct = (done / total * 100) if total else 0

    W = core.wordlist()

    def phrase_of(blob: bytes) -> str:
        try:
            return " ".join(W[i] for i in unpack(blob))
        except Exception:
            return "(bad blob)"

    rows = st.db.execute(
        "SELECT h, source, status FROM cand WHERE status IN (1,2,3) "
        "ORDER BY id DESC LIMIT 40").fetchall()
    phrases = [(phrase_of(h), src, status) for h, src, status in rows]

    found = []
    if q:
        want = [core.normalise_word(w) for w in q.lower().split()]
        if all(w is not None for w in want):
            for h, src, status in st.db.execute(
                    "SELECT h, source, status FROM cand ORDER BY id DESC LIMIT 200000"):
                idxs = unpack(h)
                if all(w in idxs for w in want):
                    found.append((phrase_of(h), src, status))
                    if len(found) >= 60:
                        break

    hits = st.all_hits()[:20]
    up = int(time.time() - _STATE["start"])
    eta = "—"
    if _STATE["rate"] > 1 and c["pending"]:
        secs = c["pending"] / _STATE["rate"]
        eta = f"{secs / 3600:.1f}h" if secs > 3600 else f"{secs / 60:.0f}m"
    last_hit = hits[0][6] if hits else "never"
    log_tail = ""
    if log and os.path.exists(log):
        with open(log, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 6000))
            log_tail = fh.read().decode("utf-8", "ignore")

    hit_rows = "".join(
        f"<tr class='hit'><td class='mono'>{p}</td><td>{ch}</td>"
        f"<td class='mono'>{addr}</td><td>{bal or '—'}</td><td>{src}</td><td>{ts}</td></tr>"
        for p, ch, addr, bal, tok, src, ts in hits) or (
        "<tr><td colspan=6 style='color:#8b93a7'>No hits yet — funded address "
        "match hone par yahan aur Telegram par aayega.</td></tr>")

    src_rows = "".join(f"<tr><td>{s}</td><td>{_fmt(n):>12}</td></tr>"
                       for s, n in c["by_source"].items())

    phrase_rows = "".join(
        f"<tr><td class='mono'>{w}</td><td>{s}</td><td>{'✓' if stt == 1 else '…'}</td></tr>"
        for w, s, stt in phrases[:25])

    found_html = ""
    if q:
        found_html = ("<h2>Search: “" + q + "” — " + str(len(found)) + " matches</h2><table>"
                      "<tr><th>Phrase</th><th>Source</th></tr>" +
                      "".join(f"<tr><td class='mono'>{w}</td><td>{s}</td></tr>"
                              for w, s, _ in found) + "</table>")

    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="refresh" content="5"><title>seedhunter</title>
<style>{CSS}</style></head><body><div class="wrap">
<h1>seedhunter <span class="badge">live</span></h1>
<div style="color:#8b93a7">{db}</div>

<div class="cards">
  <div class="card"><div class="k">Phrases tried</div><div class="v">{_fmt(done)}</div></div>
  <div class="card"><div class="k">Rate</div><div class="v">{_STATE['rate']:.0f}/s</div></div>
  <div class="card"><div class="k">Queued</div><div class="v">{_fmt(c['pending'])}</div></div>
  <div class="card"><div class="k">Candidates</div><div class="v">{_fmt(total)}</div></div>
  <div class="card"><div class="k">Hits</div><div class="v">{_fmt(c['hits'])}</div></div>
  <div class="card"><div class="k">Session uptime</div><div class="v">{up // 60}m {up % 60}s</div></div>
  <div class="card"><div class="k">ETA for queue</div><div class="v">{eta}</div></div>
  <div class="card"><div class="k">Last hit</div><div class="v" style="font-size:14px">{last_hit}</div></div>
</div>
<div class="bar"><i style="width:{min(pct, 100):.1f}%"></i></div>
<div style="color:#8b93a7">{pct:.1f}% of this batch tried · auto-refresh 5s</div>

<h2>Hits</h2>
<table><tr><th>Phrase</th><th>Chain</th><th>Address</th><th>Balance</th><th>Source</th><th>Time</th></tr>
{hit_rows}</table>

<h2>Search tried phrases</h2>
<form method="get"><input type="text" name="q" placeholder="word1 word2 ..." value="{q}">
<button type="submit">search</button></form>
{found_html}

<h2>Latest phrases tried</h2>
<table><tr><th>Phrase</th><th>Source</th><th>Status</th></tr>{phrase_rows}</table>

<h2>Sources</h2>
<table><tr><th>Source</th><th>Rows</th></tr>{src_rows}</table>

<h2>Log tail</h2><pre id="log">{log_tail[-4000:]}</pre>
</div></body></html>"""


def serve(db: str, log: str, host: str = "127.0.0.1", port: int = 8000,
          run: bool = False, workers: int = 2) -> None:
    if run:
        import subprocess

        os.makedirs(os.path.dirname(log) or ".", exist_ok=True)
        fh = open(log, "a", encoding="utf-8")
        cmd = [sys.executable, "-u", "-m", "seedhunter.cli", "run",
               "--workers", str(workers), "--scope", "deep", "--topup", "2000000"]
        subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT,
                         env={**os.environ, "SEEDHUNTER_DB": db})
        print(f"started hunt: workers={workers} db={db} log={log}", flush=True)
    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            qs = parse_qs(urlparse(self.path).query)
            q = (qs.get("q") or [""])[0].strip()
            try:
                body = render(db, log, q).encode("utf-8")
                code = 200
            except Exception as exc:  # keep the page usable while a run is writing
                body = f"<pre>{type(exc).__name__}: {exc}</pre>".encode()
                code = 500
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):  # quiet
            pass

    print(f"dashboard: http://{host}:{port}  (db={db}, log={log})", flush=True)
    ThreadingHTTPServer((host, port), H).serve_forever()


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="seedhunter.dashboard")
    ap.add_argument("--db", default=os.environ.get("SEEDHUNTER_DB", "runtime/remote.db"))
    ap.add_argument("--log", default=os.environ.get("SEEDHUNTER_LOG", "runtime/run.log"))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--run", action="store_true", help="also start a hunt loop")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args(argv)
    try:
        serve(a.db, a.log, a.host, a.port, a.run, a.workers)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
