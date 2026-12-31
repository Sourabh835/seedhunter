#!/usr/bin/env python3
"""balcheck_app.py — SeedHunter balance checker for Windows (tkinter desktop app).

Paste bot messages (or addresses) on the left, press "Check balances": every
address is extracted, deduped, probed on its explorer and shown as

    LIVE        balance > 0        (paisa hai!)
    used        real wallet, empty (history mili, ab 0)
    dead        never funded       (filter ka jhoota match)
    unknown     explorer unreachable

Run:  scripts\check_balances.bat        (or)  python scripts/balcheck_app.py
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import tkinter as tk                      # noqa: E402
from tkinter import filedialog, messagebox, ttk  # noqa: E402

try:
    from seedhunter import checker, verify
except Exception as exc:                  # pragma: no cover - startup safety
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("SeedHunter", f"seedhunter import failed:\n{exc}")
    raise SystemExit(1)

BG = "#0d1117"
CARD = "#161b22"
FG = "#e6edf3"
MUTED = "#8b949e"
ACCENT = "#2f81f7"
COLORS = {"LIVE": "#3fb950", "used": "#d29922", "dead": "#6e7681", "unknown": "#f85149"}


class App(tk.Tk):
    def __init__(self, prefill: str = ""):
        super().__init__()
        self.title("SeedHunter — Crypto Balance Checker")
        self.geometry("1180x720")
        self.minsize(900, 560)
        self.configure(bg=BG)
        try:                                   # crisp text on Windows HiDPI
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

        self.q: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.rows: list[dict] = []

        self._build()
        if prefill:
            self.txt.insert("1.0", prefill)
            self.after(400, self.start_check)

    # ------------------------------------------------------------- layout
    def _build(self) -> None:
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=14, pady=(12, 4))
        tk.Label(top, text="Crypto Balance Checker", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 15)).pack(side="left")
        tk.Label(top, text="   paste bot messages → every address gets its real balance",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side="left", pady=(6, 0))

        box = tk.Frame(self, bg=BG)
        box.pack(fill="x", padx=14)
        self.txt = tk.Text(box, height=8, bg=CARD, fg=FG, insertbackground=FG,
                           relief="flat", font=("Consolas", 10), wrap="word",
                           padx=8, pady=6)
        sb = ttk.Scrollbar(box, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        self.txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=14, pady=8)
        self.btn_check = self._btn(bar, "Check balances", self.start_check, ACCENT, "#fff")
        self._btn(bar, "Load .txt", self.load_file, CARD, FG)
        self._btn(bar, "Clear", self.clear_all, CARD, FG)
        self._btn(bar, "Copy LIVE", self.copy_live, CARD, FG)
        self._btn(bar, "Save report", self.save_as, CARD, FG)
        self.progress = ttk.Progressbar(bar, mode="determinate", length=180)
        self.progress.pack(side="right", padx=(8, 0))
        self.status = tk.Label(bar, text="idle", bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.status.pack(side="right", padx=6)

        table = tk.Frame(self, bg=BG)
        table.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=FG,
                        rowheight=24, borderwidth=0, font=("Consolas", 9))
        style.configure("Treeview.Heading", background="#21262d", foreground=FG,
                        font=("Segoe UI Semibold", 9), relief="flat")
        style.map("Treeview", background=[("selected", "#1f6feb")])
        cols = ("status", "chain", "address", "detail", "phrase")
        self.tree = ttk.Treeview(table, columns=cols, show="headings", selectmode="browse")
        for c, w, t in (("status", 70, "Status"), ("chain", 66, "Chain"),
                        ("address", 320, "Address"), ("detail", 300, "Balance / history"),
                        ("phrase", 380, "Phrase")):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w", stretch=(c in ("detail", "phrase")))
        vs = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        for v, color in COLORS.items():
            self.tree.tag_configure(v, foreground=color)
        self.tree.bind("<Double-1>", self.copy_selected)
        self.hint = tk.Label(self, text="double-click a row to copy its address",
                             bg=BG, fg=MUTED, font=("Segoe UI", 8))
        self.hint.pack(anchor="w", padx=16, pady=(0, 8))

    def _btn(self, parent, text, cmd, bg, fg):
        b = tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg, relief="flat",
                      padx=12, pady=6, cursor="hand2", font=("Segoe UI Semibold", 9),
                      activebackground="#1f6feb", activeforeground="#fff")
        b.pack(side="left", padx=(0, 6))
        return b

    # ------------------------------------------------------------- actions
    def load_file(self) -> None:
        path = filedialog.askopenfilename(title="Open pasted messages",
                                          filetypes=[("Text", "*.txt"), ("All", "*.*")])
        if not path:
            return
        with open(path, encoding="utf-8", errors="ignore") as fh:
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", fh.read())

    def clear_all(self) -> None:
        self.txt.delete("1.0", "end")
        self._wipe_table()
        self.rows = []
        self.status.config(text="idle")
        self.progress["value"] = 0

    def copy_live(self) -> None:
        live = [r for r in self.rows if r["verdict"] == "LIVE"]
        if not live:
            messagebox.showinfo("SeedHunter", "No LIVE address in the last check.")
            return
        self.clipboard_clear()
        self.clipboard_append("\n".join(f"{r['chain']} {r['addr']} {r['detail']}" for r in live))
        self.status.config(text=f"copied {len(live)} LIVE address(es)")

    def save_as(self) -> None:
        if not self.rows:
            messagebox.showinfo("SeedHunter", "Run a check first.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".txt",
                                           initialfile="check_report.txt",
                                           filetypes=[("Text", "*.txt")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(checker.render(self.rows) + "\n")
        self.status.config(text=f"saved {os.path.basename(path)}")

    def copy_selected(self, _evt=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        vals = self.tree.item(sel[0], "values")
        self.clipboard_clear()
        self.clipboard_append(vals[2])
        self.status.config(text=f"copied {vals[2]}")

    # ------------------------------------------------------------- checking
    def _wipe_table(self) -> None:
        for iid in self.tree.get_children():
            self.tree.delete(iid)

    def start_check(self) -> None:
        text = self.txt.get("1.0", "end").strip()
        if not text:
            messagebox.showinfo("SeedHunter", "Paste the bot messages (or addresses) first.")
            return
        if self.worker and self.worker.is_alive():
            return
        self._wipe_table()
        self.rows = []
        self.progress["value"] = 0
        self.status.config(text="extracting addresses…")
        self.btn_check.config(state="disabled")
        self.worker = threading.Thread(target=self._run, args=(text,), daemon=True)
        self.worker.start()
        self.after(120, self._poll)

    def _run(self, text: str) -> None:
        try:
            items = checker.extract(text)
            self.q.put(("total", len(items)))
            rows = []
            for i, it in enumerate(items, 1):
                p = verify.probe(it["chain"], it["addr"])
                row = {**it, "p": p, "verdict": checker.verdict(p),
                       "detail": verify.fmt_probe(it["chain"], p)}
                rows.append(row)
                self.q.put(("row", row, i))
                time.sleep(0.12)
            # explorers throttle bursts: one more try for the unreachable ones
            for r in rows:
                if r["verdict"] == "unknown":
                    time.sleep(2.0)
                    p = verify.probe(r["chain"], r["addr"])
                    if p["balance"] is not None:
                        r["p"], r["verdict"] = p, checker.verdict(p)
                        r["detail"] = verify.fmt_probe(r["chain"], p)
                        self.q.put(("refresh", r))
            rows.sort(key=lambda r: (checker._ORDER[r["verdict"]], r["chain"]))
            checker.save_report(rows)
            self.q.put(("done", rows))
        except Exception as exc:  # noqa: BLE001
            self.q.put(("error", str(exc)))

    def _poll(self) -> None:
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "total":
                    self.total = msg[1]
                    self.progress["maximum"] = max(1, self.total)
                    self.status.config(text=f"checking {self.total} addresses…")
                elif kind == "row":
                    row, i = msg[1], msg[2]
                    self._insert(row)
                    self.progress["value"] = i
                    self.status.config(text=f"checking… {i}/{self.total}")
                elif kind == "refresh":
                    self._refresh(msg[1])
                elif kind == "done":
                    rows = msg[1]
                    self.rows = rows
                    self._wipe_table()
                    for r in rows:
                        self._insert(r)
                    self.btn_check.config(state="normal")
                    live = sum(1 for r in rows if r["verdict"] == "LIVE")
                    used = sum(1 for r in rows if r["verdict"] == "used")
                    dead = sum(1 for r in rows if r["verdict"] == "dead")
                    unk = sum(1 for r in rows if r["verdict"] == "unknown")
                    self.progress["value"] = self.progress["maximum"]
                    self.status.config(
                        text=f"done — LIVE {live} | used {used} | dead {dead} | unknown {unk}")
                    return
                elif kind == "error":
                    self.btn_check.config(state="normal")
                    self.status.config(text="error")
                    messagebox.showerror("SeedHunter", msg[1])
                    return
        except queue.Empty:
            pass
        self.after(120, self._poll)

    def _insert(self, row: dict) -> None:
        iid = f"{row['chain']}:{row['addr']}"
        if self.tree.exists(iid):
            self.tree.delete(iid)
        self.tree.insert("", "end", iid=iid, tags=(row["verdict"],),
                         values=(row["verdict"], row["chain"], row["addr"],
                                 row["detail"], row["phrase"]))

    def _refresh(self, row: dict) -> None:
        self._insert(row)


def selftest(text: str) -> int:
    """Headless check of the pipeline the UI uses (no window)."""
    items = checker.extract(text)
    rows = []
    for it in items:
        p = verify.probe(it["chain"], it["addr"])
        rows.append({**it, "p": p, "verdict": checker.verdict(p),
                     "detail": verify.fmt_probe(it["chain"], p)})
    rows.sort(key=lambda r: (checker._ORDER[r["verdict"]], r["chain"]))
    print(checker.render(rows))
    return 0


def main() -> int:
    args = sys.argv[1:]
    if "--selftest" in args:
        i = args.index("--selftest")
        text = args[i + 1] if len(args) > i + 1 else sys.stdin.read()
        return selftest(text)
    prefill = ""
    if "--text" in args:
        prefill = args[args.index("--text") + 1]
    App(prefill).mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
