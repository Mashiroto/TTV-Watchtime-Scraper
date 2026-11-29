"""
Watchtime Snapshot - StreamElements watchtime scraper for giveaways.
No extra packages needed (only Python's standard library).

1. Paste your JWT token, click "Scrape watchtime".
2. Save the result as a snapshot file at the start of the giveaway.
3. At the end: scrape again, load the start snapshot as baseline,
   set the minimum hours and click "Calculate giveaway list".

   
Changelog:
- 1.0.1: Smaller input boxes, scraping by chanel name, snapshot layout, user profile pop out.
- 1.0.0: Initial version (Watchtime Leaderboard, snapshot up/download, calculator conditions).
"""

import json
import queue
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

API = "https://api.streamelements.com/kappa/v2"

BG = "#16161a"
PANEL = "#1f1f26"
FIELD = "#2a2a33"
FG = "#e8e8ee"
MUTED = "#8b8b99"
ACCENT = "#9146ff"
ACCENT_HOVER = "#a970ff"

SORT_OPTIONS = [
    "Most watchtime first",
    "Least watchtime first",
    "A - Z",
    "Z - A",
    "Shortest name first",
    "Longest name first",
]


# ---------------------------------------------------------------- API ----
def api_get(path, token):
    headers = {"Accept": "application/json", "User-Agent": "WatchtimeSnapshot/1.0"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(API + path, headers=headers)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429:  # rate limited -> wait and retry
                time.sleep(2 * (attempt + 1))
                continue
            if e.code in (401, 403):
                raise RuntimeError("Access denied (HTTP %d). Without a token this only works if the channel's leaderboard is public - otherwise add a JWT token." % e.code)
            raise RuntimeError("HTTP %d: %s" % (e.code, e.reason))
        except urllib.error.URLError as e:
            raise RuntimeError("Network error: %s" % e.reason)
    raise RuntimeError("Rate limited for too long, try again in a minute.")


def read_entry(entry):
    """Returns (username, minutes) or None. Tolerant about field names."""
    name = entry.get("username") or entry.get("name")
    if not name:
        return None
    for key in ("minutes", "watchtime", "timeOnline", "time_online"):
        if key in entry:
            try:
                return str(name).lower(), float(entry[key])
            except (TypeError, ValueError):
                pass
    return None


def scrape_worker(token, channel_id, q):
    try:
        channel_id = channel_id.strip()
        is_id = len(channel_id) == 24 and all(c in "0123456789abcdefABCDEF" for c in channel_id)
        if not is_id:
            q.put(("status", "Looking up channel ID..."))
            if channel_id:  # a channel name was typed
                info = api_get("/channels/" + channel_id.lower(), token)
            else:  # empty -> your own channel (needs token)
                info = api_get("/channels/me", token)
            channel_id = info["_id"]

        users = {}
        offset, limit, total = 0, 100, None
        while True:
            data = api_get(
                "/points/%s/watchtime?limit=%d&offset=%d" % (channel_id, limit, offset),
                token,
            )
            if isinstance(data, dict):
                batch = data.get("users", [])
                if total is None:
                    total = data.get("_total")
            else:
                batch = data
            if not batch:
                break

            before = len(users)
            skipped = 0
            for entry in batch:
                parsed = read_entry(entry)
                if parsed is None:
                    if not entry.get("username") and not entry.get("name"):
                        skipped += 1  # empty/deleted account name -> skip it
                        continue
                    raise RuntimeError(
                        "Unexpected response format. First entry was:\n%s" % json.dumps(entry)[:300]
                    )
                users[parsed[0]] = parsed[1]
            if len(users) == before and not skipped:  # nothing new -> stop (safety)
                break

            offset += len(batch)
            q.put(("progress", len(users), total))
            if total and offset >= total:
                break
            time.sleep(0.15)

        q.put(("done", users, channel_id))
    except Exception as e:  # noqa
        q.put(("error", str(e)))


# ------------------------------------------------------------ helpers ----
def fmt(minutes):
    m = int(round(minutes))
    return "%dh %02dm" % (m // 60, m % 60)


# ---------------------------------------------------------------- App ----
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Watchtime Snapshot")
        self.geometry("900x800")
        self.minsize(920, 700)
        self.configure(bg=BG)

        self.current = {}      # username -> minutes (latest scrape / loaded)
        self.baseline = {}     # username -> minutes (start snapshot)
        self.mode = "all"      # "all" or "gained"
        self.channel_id = ""
        self.q = queue.Queue()

        self._style()
        self._build()
        self.after(100, self._poll)

    # ---- styling
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, fieldbackground=FIELD, font=("Segoe UI", 10))
        s.configure("TFrame", background=BG)
        s.configure("Panel.TFrame", background=PANEL)
        s.configure("TLabel", background=BG, foreground=FG)
        s.configure("Muted.TLabel", background=BG, foreground=MUTED)
        s.configure("Panel.TLabel", background=PANEL, foreground=FG)
        s.configure("TEntry", fieldbackground=FIELD, foreground=FG, bordercolor=FIELD,
                    lightcolor=FIELD, darkcolor=FIELD, insertcolor=FG, padding=6)
        s.configure("TCombobox", fieldbackground=FIELD, background=FIELD, foreground=FG,
                    arrowcolor=FG, bordercolor=FIELD, padding=4)
        s.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", FG)])
        s.configure("TCheckbutton", background=BG, foreground=MUTED)
        s.map("TCheckbutton", background=[("active", BG)])
        s.configure("Accent.TButton", background=ACCENT, foreground="white", borderwidth=0,
                    padding=(14, 8), font=("Segoe UI", 10, "bold"))
        s.map("Accent.TButton", background=[("active", ACCENT_HOVER), ("disabled", "#4a3a73")])
        s.configure("Dark.TButton", background=FIELD, foreground=FG, borderwidth=0, padding=(12, 8))
        s.map("Dark.TButton", background=[("active", "#3a3a46")])
        s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG,
                    borderwidth=0, rowheight=26)
        s.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", "white")])
        s.configure("Treeview.Heading", background=FIELD, foreground=FG, borderwidth=0,
                    font=("Segoe UI", 10, "bold"), padding=6)
        s.map("Treeview.Heading", background=[("active", FIELD)])
        s.configure("Horizontal.TProgressbar", troughcolor=FIELD, background=ACCENT,
                    bordercolor=FIELD, lightcolor=ACCENT, darkcolor=ACCENT)
        s.configure("Vertical.TScrollbar", background=FIELD, troughcolor=PANEL,
                    bordercolor=PANEL, arrowcolor=FG)

    # ---- layout
    def _build(self):
        pad = {"padx": 16}

        ttk.Label(self, text="Watchtime Snapshot", font=("Segoe UI", 18, "bold")).pack(
            anchor="w", pady=(14, 0), **pad)
        ttk.Label(self, text="StreamElements watchtime for giveaways", style="Muted.TLabel").pack(
            anchor="w", pady=(0, 10), **pad)

        # connection box
        box = ttk.Frame(self, style="Panel.TFrame", padding=12)
        box.pack(fill="x", **pad)
        box.columnconfigure(1, weight=1)

        ttk.Label(box, text="JWT token", style="Panel.TLabel").grid(row=0, column=0, sticky="w", pady=4)
        self.token_var = tk.StringVar()
        self.token_entry = ttk.Entry(box, textvariable=self.token_var, show="*")
        self.token_entry.grid(row=0, column=1, sticky="ew", padx=10, pady=6)
        self.show_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(box, text="Show", variable=self.show_var, command=self._toggle_token).grid(
            row=0, column=2)

        ttk.Label(box, text="Channel ID", style="Panel.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        self.channel_var = tk.StringVar()
        ttk.Entry(box, textvariable=self.channel_var).grid(row=1, column=1, sticky="ew", padx=10, pady=6)
        ttk.Label(box, text="optional - auto-detected", style="Muted.TLabel",
                  background=PANEL).grid(row=1, column=2)

        self.scrape_btn = ttk.Button(box, text="Scrape watchtime", style="Accent.TButton",
                                     command=self.start_scrape)
        self.scrape_btn.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(10, 0))

        # progress
        self.progress = ttk.Progressbar(self, mode="determinate")
        self.progress.pack(fill="x", pady=(10, 0), **pad)
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(self, textvariable=self.status_var, style="Muted.TLabel").pack(anchor="w", **pad)

        # toolbar
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(10, 6), **pad)
        ttk.Label(bar, text="Search").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self.refresh())
        ttk.Entry(bar, textvariable=self.search_var, width=22).pack(side="left", padx=(6, 16))
        ttk.Label(bar, text="Sort").pack(side="left")
        self.sort_var = tk.StringVar(value=SORT_OPTIONS[0])
        cb = ttk.Combobox(bar, textvariable=self.sort_var, values=SORT_OPTIONS,
                          state="readonly", width=22)
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
        self.count_var = tk.StringVar(value="0 users")
        ttk.Label(bar, textvariable=self.count_var, style="Muted.TLabel").pack(side="right")

        # table
        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, **pad)
        cols = ("rank", "user", "open", "time", "minutes")
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings", selectmode="browse", height=6)
        self.tree.heading("rank", text="#")
        self.tree.heading("user", text="Username")
        self.tree.heading("open", text="")
        self.tree.heading("time", text="Watchtime")
        self.tree.heading("minutes", text="Minutes")
        self.tree.column("rank", width=60, anchor="center", stretch=False)
        self.tree.column("user", width=320)
        self.tree.column("open", width=44, anchor="center", stretch=False)
        self.tree.column("time", width=140, anchor="center")
        self.tree.column("minutes", width=100, anchor="center")
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<Motion>", self._on_tree_hover)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        # snapshot buttons
        snap = ttk.Frame(self)
        snap.pack(fill="x", pady=(10, 4), **pad)
        ttk.Button(snap, text="Save snapshot", style="Dark.TButton",
                   command=self.save_snapshot).pack(side="left")
        ttk.Button(snap, text="Load snapshot", style="Dark.TButton",
                   command=self.load_snapshot).pack(side="left", padx=8)

        # giveaway box
        gv = ttk.Frame(self, style="Panel.TFrame", padding=10)
        gv.pack(fill="x", pady=(4, 14), **pad)
        ttk.Button(gv, text="Load start snapshot (baseline)", style="Dark.TButton",
                   command=self.load_baseline).pack(side="left")
        self.base_var = tk.StringVar(value="no baseline")
        ttk.Label(gv, textvariable=self.base_var, style="Panel.TLabel",
                  foreground=MUTED).pack(side="left", padx=8)
        ttk.Label(gv, text="Min hours", style="Panel.TLabel").pack(side="left", padx=(12, 4))
        self.min_var = tk.StringVar(value="4")
        ttk.Entry(gv, textvariable=self.min_var, width=5).pack(side="left")
        ttk.Button(gv, text="Calculate giveaway list", style="Accent.TButton",
                   command=self.calculate).pack(side="left", padx=10)
        ttk.Button(gv, text="Copy names", style="Dark.TButton",
                   command=self.copy_names).pack(side="left")
        ttk.Button(gv, text="Show all", style="Dark.TButton",
                   command=self.show_all).pack(side="left", padx=(8, 0))

    # ---- actions
    def _toggle_token(self):
        self.token_entry.configure(show="" if self.show_var.get() else "*")

    def start_scrape(self):
        token = self.token_var.get().strip()
        if not token and not self.channel_var.get().strip():
            messagebox.showwarning("Missing info", "Enter a channel name or ID (token optional for public channels), or your JWT token for your own channel.")
            return
        self.scrape_btn.state(["disabled"])
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.status_var.set("Connecting...")
        threading.Thread(
            target=scrape_worker,
            args=(token, self.channel_var.get().strip(), self.q),
            daemon=True,
        ).start()

    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "status":
                    self.status_var.set(msg[1])
                elif kind == "progress":
                    _, n, total = msg
                    if total:
                        self.progress.stop()
                        self.progress.configure(mode="determinate", maximum=total, value=n)
                        self.status_var.set("Scraping... %d / %d users" % (n, total))
                    else:
                        self.status_var.set("Scraping... %d users" % n)
                elif kind == "done":
                    _, users, channel_id = msg
                    self.progress.stop()
                    self.progress.configure(mode="determinate", maximum=100, value=100)
                    self.current = users
                    self.channel_id = channel_id
                    self.mode = "all"
                    self.status_var.set("Done - %d users scraped." % len(users))
                    self.scrape_btn.state(["!disabled"])
                    self.refresh()
                elif kind == "error":
                    self.progress.stop()
                    self.progress.configure(mode="determinate", value=0)
                    self.status_var.set("Error.")
                    self.scrape_btn.state(["!disabled"])
                    messagebox.showerror("Scrape failed", msg[1])
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def rows(self):
        """Returns list of (name, value) for the current view, filtered + sorted."""
        if self.mode == "gained":
            try:
                min_min = float(self.min_var.get().replace(",", ".")) * 60
            except ValueError:
                min_min = 0
            data = {}
            for name, mins in self.current.items():
                gained = mins - self.baseline.get(name, 0)
                if gained >= min_min and gained > 0:
                    data[name] = gained
        else:
            data = self.current

        q = self.search_var.get().strip().lower()
        items = [(n, v) for n, v in data.items() if q in n]

        s = self.sort_var.get()
        if s == SORT_OPTIONS[0]:
            items.sort(key=lambda x: (-x[1], x[0]))
        elif s == SORT_OPTIONS[1]:
            items.sort(key=lambda x: (x[1], x[0]))
        elif s == SORT_OPTIONS[2]:
            items.sort(key=lambda x: x[0])
        elif s == SORT_OPTIONS[3]:
            items.sort(key=lambda x: x[0], reverse=True)
        elif s == SORT_OPTIONS[4]:
            items.sort(key=lambda x: (len(x[0]), x[0]))
        elif s == SORT_OPTIONS[5]:
            items.sort(key=lambda x: (-len(x[0]), x[0]))
        return items

    def refresh(self):
        self.tree.heading("time", text="Gained" if self.mode == "gained" else "Watchtime")
        self.tree.delete(*self.tree.get_children())
        items = self.rows()
        for i, (name, mins) in enumerate(items, 1):
            self.tree.insert("", "end", values=(i, name, "↗", fmt(mins), int(round(mins))))
        label = "qualified users" if self.mode == "gained" else "users"
        self.count_var.set("%d %s" % (len(items), label))

    def _on_tree_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        if self.tree.identify_column(event.x) != "#3":  # the "open" column
            return
        row = self.tree.identify_row(event.y)
        if row:
            name = self.tree.set(row, "user")
            webbrowser.open("https://www.twitch.tv/" + name)

    def _on_tree_hover(self, event):
        over_link = (self.tree.identify_region(event.x, event.y) == "cell"
                     and self.tree.identify_column(event.x) == "#3"
                     and self.tree.identify_row(event.y))
        self.tree.configure(cursor="hand2" if over_link else "")

    def save_snapshot(self):
        if not self.current:
            messagebox.showinfo("Nothing to save", "Scrape or load data first.")
            return
        default = "watchtime_%s.json" % datetime.now().strftime("%Y-%m-%d_%H-%M")
        path = filedialog.asksaveasfilename(defaultextension=".json", initialfile=default,
                                            filetypes=[("Snapshot", "*.json")])
        if not path:
            return
        ordered = dict(sorted(self.current.items(), key=lambda x: (-x[1], x[0])))
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"created": datetime.now().isoformat(timespec="seconds"),
                       "channel_id": self.channel_id,
                       "users": ordered}, f, indent=2, ensure_ascii=False)
        self.status_var.set("Snapshot saved.")

    def _read_snapshot(self):
        path = filedialog.askopenfilename(filetypes=[("Snapshot", "*.json")])
        if not path:
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            users = {str(k).lower(): float(v) for k, v in data["users"].items()}
            return users, data.get("created", "unknown date")
        except Exception as e:  # noqa
            messagebox.showerror("Invalid file", "Could not read snapshot:\n%s" % e)
            return None

    def load_snapshot(self):
        res = self._read_snapshot()
        if res:
            self.current, created = res
            self.mode = "all"
            self.status_var.set("Loaded snapshot from %s (%d users)." % (created, len(self.current)))
            self.refresh()

    def load_baseline(self):
        res = self._read_snapshot()
        if res:
            self.baseline, created = res
            self.base_var.set("baseline: %s" % created)

    def calculate(self):
        if not self.current:
            messagebox.showinfo("No data", "Scrape (or load) the current watchtime first.")
            return
        if not self.baseline:
            messagebox.showinfo("No baseline", "Load your start snapshot first.")
            return
        self.mode = "gained"
        self.refresh()

    def show_all(self):
        self.mode = "all"
        self.refresh()

    def copy_names(self):
        names = [n for n, _ in self.rows()]
        if not names:
            return
        self.clipboard_clear()
        self.clipboard_append("\n".join(names))
        self.status_var.set("Copied %d names to clipboard." % len(names))


if __name__ == "__main__":
    App().mainloop()
