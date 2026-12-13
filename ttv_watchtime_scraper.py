"""
Watchtime Snapshot v2 - StreamElements watchtime scraper + giveaway picker.
Only Python's standard library is needed (no pip installs). Windows recommended
(the rounded custom window uses a Windows-only transparency feature).

Watchtime tab : scrape the watchtime leaderboard, search/sort it, save/load snapshots.
Giveaway tab  : load start + end snapshot, set the conditions, spin the lucky wheel.


Changelog:
- 1.1.1: GUI overwork again, leaderboard two colored, twitch user link pop out button.
- 1.1.0: GUI overwork, integrated giveaway with custom conditions and random picker.
- 1.0.1: Smaller input boxes, scraping by chanel name, snapshot layout, user profile pop out.
- 1.0.0: Initial version (Watchtime Leaderboard, snapshot up/download, calculator conditions).
"""

import ctypes
import json
import math
import queue
import random
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from tkinter import filedialog, ttk

API = "https://api.streamelements.com/kappa/v2"

# ------------------------------------------------------------- palette ----
KEY = "#010203"        # transparent key colour (corners of the window)
BASE = "#150a33"       # window background (dark purple)
PANEL = "#1f1048"      # cards / panels
FIELD = "#2b1766"      # inputs, inactive buttons
FIELD_HI = "#3a2085"   # hover / secondary buttons
ROW_ALT = "#1a0d3f"      # every second leaderboard row
EDGE = "#2e1a6e"       # subtle border for dark buttons / panels
LINE = "#4a2c9c"       # thin borders
FG = "#f3ebff"
MUTED = "#a999d6"
PINK = "#c23a85"
PINK_HI = "#d9529b"
WARN = "#ffc15e"
GOOD = "#7ee787"
BAD = "#ff6b81"
WHEEL_COLORS = ["#c23a85", "#6d28d9", "#c026d3", "#4c1d95", "#db2777", "#7c3aed", "#9d174d", "#a855f7"]
SECONDARY = dict(bg=BASE, hover=FIELD, outline=EDGE)   # dark buttons

SORT_OPTIONS = [
    "Most watchtime first",
    "Least watchtime first",
    "A - Z",
    "Z - A",
    "Shortest name first",
    "Longest name first",
]

WHEEL_MAX = 24                       # max names drawn on the wheel
WCX, WCY, WR = 155, 168, 136         # wheel centre + radius


def F(size=10, bold=False):
    return ("Segoe UI", size, "bold" if bold else "normal")


# ---------------------------------------------------------------- API ----
def api_get(path, token):
    headers = {"Accept": "application/json", "User-Agent": "WatchtimeSnapshot/2.0"}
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
                raise RuntimeError(
                    "Access denied (HTTP %d). Without a token this only works if the channel's "
                    "leaderboard is public - otherwise add a JWT token." % e.code)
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


def scrape_worker(token, channel, q):
    try:
        channel = channel.strip()
        is_id = len(channel) == 24 and all(c in "0123456789abcdefABCDEF" for c in channel)
        if is_id:
            channel_id = channel
        else:
            q.put(("status", "Looking up channel ID..."))
            if channel:
                info = api_get("/channels/" + channel.lower(), token)
            else:
                info = api_get("/channels/me", token)
            channel_id = info["_id"]

        users = {}
        offset, limit, total = 0, 100, None
        while True:
            data = api_get(
                "/points/%s/watchtime?limit=%d&offset=%d" % (channel_id, limit, offset), token)
            if isinstance(data, dict):
                batch = data.get("users", [])
                if total is None:
                    total = data.get("_total")
            else:
                batch = data
            if not batch:
                break
            print(json.dumps(batch[0]))

            before = len(users)
            skipped = 0
            for entry in batch:
                parsed = read_entry(entry)
                if parsed is None:
                    if not entry.get("username") and not entry.get("name"):
                        skipped += 1  # empty/deleted account name -> skip
                        continue
                    raise RuntimeError(
                        "Unexpected response format. First entry was:\n%s" % json.dumps(entry)[:300])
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


def fmt(minutes):
    m = int(round(minutes))
    return "%dh %02dm" % (m // 60, m % 60)


# ------------------------------------------------------ custom widgets ----
def rrect(c, x1, y1, x2, y2, r, **kw):
    """Rounded rectangle on a canvas."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r,
           x2, y2 - r, x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


class PillButton(tk.Canvas):
    def __init__(self, parent, text, command, width=150, height=36, bg=PINK, hover=PINK_HI,
                 fg="white", parent_bg=BASE, font=None, outline=""):
        super().__init__(parent, width=width, height=height, bg=parent_bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self.label, self.command = text, command
        self.base, self.hover_col, self.fg = bg, hover, fg
        self.edge = outline
        self.btn_font = font or F(10, True)
        self.enabled, self._hover = True, False
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", self._click)

    def _set_hover(self, v):
        self._hover = v
        self._draw()

    def _click(self, e):
        inside = 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()
        if self.enabled and inside and self.command:
            self.command()

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if self.enabled:
            col, fg = (self.hover_col if self._hover else self.base), self.fg
        else:
            col, fg = FIELD, MUTED
        rrect(self, 1, 1, w - 1, h - 1, h / 2, fill=col,
             outline=self.edge if self.enabled else "", width=2)
        self.create_text(w / 2, h / 2, text=self.label, fill=fg, font=self.btn_font)

    def set_text(self, text):
        self.label = text
        self._draw()

    def set_enabled(self, value):
        self.enabled = value
        self.configure(cursor="hand2" if value else "arrow")
        self._draw()


class PillEntry(tk.Canvas):
    """Rounded text input. reveal=True adds a show/hide toggle (for secrets)."""

    def __init__(self, parent, textvariable=None, width=300, height=38, parent_bg=BASE,
                 fill=FIELD, reveal=False):
        super().__init__(parent, width=width, height=height, bg=parent_bg,
                         highlightthickness=0, bd=0)
        self.fill, self.reveal, self.hidden = fill, reveal, reveal
        self.outline = LINE
        self.entry = tk.Entry(self, textvariable=textvariable, bg=fill, fg=FG,
                              insertbackground=FG, relief="flat", bd=0, highlightthickness=0,
                              font=F(10), show="*" if reveal else "")
        self._win = self.create_window(0, 0, window=self.entry, anchor="w")
        self.entry.bind("<FocusIn>", lambda e: self._set_outline(PINK))
        self.entry.bind("<FocusOut>", lambda e: self._set_outline(LINE))
        self.bind("<Configure>", self._draw)

    def _set_outline(self, col):
        self.outline = col
        self._draw()

    def _toggle(self, _e=None):
        self.hidden = not self.hidden
        self.entry.configure(show="*" if self.hidden else "")
        self._draw()

    def _draw(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        self.delete("pill")
        self.delete("reveal")
        rrect(self, 1, 1, w - 1, h - 1, h / 2, fill=self.fill, outline=self.outline,
              width=2, tags="pill")
        self.tag_lower("pill")
        right = h / 2
        if self.reveal:
            self.create_text(w - h / 2, h / 2, text="show" if self.hidden else "hide",
                             fill=MUTED, font=F(9), anchor="e", tags="reveal")
            self.tag_bind("reveal", "<Button-1>", self._toggle)
            self.tag_bind("reveal", "<Enter>", lambda e: self.configure(cursor="hand2"))
            self.tag_bind("reveal", "<Leave>", lambda e: self.configure(cursor=""))
            right = h / 2 + 40
        self.coords(self._win, h / 2, h / 2)
        self.itemconfigure(self._win, width=max(10, w - h / 2 - right), height=max(10, h - 14))


class Segmented(tk.Canvas):
    """Segmented button (pill with a highlighted selected option)."""

    def __init__(self, parent, options, command=None, width=320, height=42, parent_bg=BASE):
        super().__init__(parent, width=width, height=height, bg=parent_bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self.options, self.command, self.index = options, command, 0
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._click)

    def _click(self, e):
        n = len(self.options)
        i = min(n - 1, max(0, int(e.x / (self.winfo_width() / n))))
        if i != self.index:
            self.select(i)
            if self.command:
                self.command(i)

    def select(self, i):
        self.index = i
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        n = len(self.options)
        rrect(self, 1, 1, w - 1, h - 1, h / 2, fill=FIELD, outline=LINE, width=2)
        seg = (w - 8) / n
        x1 = 4 + self.index * seg
        rrect(self, x1, 4, x1 + seg, h - 4, (h - 8) / 2, fill=PINK, outline="")
        for i, opt in enumerate(self.options):
            self.create_text(4 + seg * i + seg / 2, h / 2, text=opt, font=F(10, True),
                             fill="white" if i == self.index else MUTED)


class RoundPanel(tk.Canvas):
    """Rounded card. Put children into panel.inner."""

    def __init__(self, parent, fill=PANEL, radius=28, pad=18, parent_bg=BASE):
        super().__init__(parent, bg=parent_bg, highlightthickness=0, bd=0)
        self.fill, self.radius, self.pad = fill, radius, pad
        self.inner = tk.Frame(self, bg=fill)
        self._win = self.create_window(pad, pad, window=self.inner, anchor="nw")
        self.bind("<Configure>", self._draw)

    def _draw(self, e):
        w, h = e.width, e.height
        self.delete("bg")
        rrect(self, 1, 1, w - 1, h - 1, self.radius, fill=self.fill, outline=EDGE,
              width=1, tags="bg")
        self.tag_lower("bg")
        self.itemconfigure(self._win, width=max(10, w - 2 * self.pad),
                           height=max(10, h - 2 * self.pad))


# ---------------------------------------------------------------- App ----
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Watchtime Snapshot")
        self.overrideredirect(True)
        self.configure(bg=KEY)
        try:
            self.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        self.geometry("1100x830+100+20")
        self.minsize(1000, 770)

        # data
        self.current = {}            # latest scrape / loaded snapshot
        self.q = queue.Queue()
        self.start_data, self.end_data = {}, {}
        self.entrants, self.pool, self.winners = [], [], []
        self.spinning = False
        self.rot = 0.0
        self.rng = random.SystemRandom()
        self._maxed = False
        self._minimized = False
        self.wheel_slices, self.wheel_arcs, self.wheel_texts = [], [], []
        self.wheel_starts, self.wheel_spans = [], []

        self._style()
        self._build_shell()
        self._build_watch_page()
        self._build_giveaway_page()
        self._show_page(0)

        self.bind("<Map>", self._on_map)
        self.after(150, self._fix_taskbar)
        self.after(100, self._poll)

    # ------------------------------------------------------------ style
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG,
                    borderwidth=0, rowheight=28, font=F(10))
        s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        s.map("Treeview", background=[("selected", PINK)], foreground=[("selected", "white")])
        s.configure("Treeview.Heading", background=FIELD, foreground=FG, relief="flat",
                    borderwidth=0, font=F(10, True), padding=8)
        s.map("Treeview.Heading", background=[("active", FIELD_HI)])
        s.configure("Vertical.TScrollbar", background=FIELD_HI, troughcolor=PANEL,
                    bordercolor=PANEL, lightcolor=FIELD_HI, darkcolor=FIELD_HI,
                    arrowcolor=FG, relief="flat")
        s.map("Vertical.TScrollbar", background=[("active", PINK)])
        s.configure("Horizontal.TProgressbar", troughcolor=FIELD, background=PINK,
                    bordercolor=FIELD, lightcolor=PINK, darkcolor=PINK, thickness=10)
        s.configure("TCombobox", fieldbackground=FIELD, background=FIELD_HI, foreground=FG,
                    arrowcolor=FG, bordercolor=LINE, lightcolor=FIELD, darkcolor=FIELD,
                    padding=5)
        s.map("TCombobox", fieldbackground=[("readonly", FIELD)],
              foreground=[("readonly", FG)], background=[("active", FIELD_HI)])
        self.option_add("*TCombobox*Listbox.background", FIELD)
        self.option_add("*TCombobox*Listbox.foreground", FG)
        self.option_add("*TCombobox*Listbox.selectBackground", PINK)
        self.option_add("*TCombobox*Listbox.selectForeground", "white")

    # ----------------------------------------------------- window shell
    def _build_shell(self):
        self.bg = tk.Canvas(self, bg=KEY, highlightthickness=0, bd=0)
        self.bg.place(x=0, y=0, relwidth=1, relheight=1)
        self.bg.bind("<Configure>", self._draw_window)
        self.body = tk.Frame(self, bg=BASE)
        self.body.place(x=22, y=22, relwidth=1, relheight=1, width=-44, height=-44)

        bar = tk.Frame(self.body, bg=BASE, height=40)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        title = tk.Label(bar, text="\u25c6  Watchtime Snapshot", bg=BASE, fg=MUTED, font=F(9, True))
        title.pack(side="left", padx=(34, 0))
        ctrl = tk.Frame(bar, bg=BASE)
        ctrl.pack(side="right", padx=(0, 30))
        for text, cmd, hover in (("\u2014", self.minimize, FIELD_HI),
                                 ("\u2610", self.toggle_max, FIELD_HI),
                                 ("\u2715", self.destroy, "#e11d48")):
            lb = tk.Label(ctrl, text=text, bg=BASE, fg=FG, font=F(11), width=4, cursor="hand2")
            lb.pack(side="left")
            lb.bind("<Enter>", lambda e, l=lb, h=hover: l.configure(bg=h))
            lb.bind("<Leave>", lambda e, l=lb: l.configure(bg=BASE))
            lb.bind("<Button-1>", lambda e, c=cmd: c())
        for w in (bar, title):
            w.bind("<ButtonPress-1>", self._start_move)
            w.bind("<B1-Motion>", self._on_move)
            w.bind("<Double-Button-1>", lambda e: self.toggle_max())

        tabs = tk.Frame(self.body, bg=BASE)
        tabs.pack(fill="x", pady=(2, 12))
        self.tabs = Segmented(tabs, ["Watchtime", "Giveaway"], self._show_page,
                              width=340, height=44, parent_bg=BASE)
        self.tabs.pack()

        self.pages = tk.Frame(self.body, bg=BASE)
        self.pages.pack(fill="both", expand=True)
        self.page_watch = tk.Frame(self.pages, bg=BASE)
        self.page_give = tk.Frame(self.pages, bg=BASE)

        grip = tk.Label(self.body, text="\u25e2", bg=BASE, fg=LINE, font=F(10),
                        cursor="size_nw_se")
        grip.place(relx=1.0, rely=1.0, anchor="se", x=-6, y=-4)
        grip.bind("<ButtonPress-1>", self._start_resize)
        grip.bind("<B1-Motion>", self._on_resize)

    def _draw_window(self, e):
        self.bg.delete("all")
        rrect(self.bg, 1, 1, e.width - 1, e.height - 1, 0 if self._maxed else 64,
              fill=BASE, outline="#241256", width=1)

    def _show_page(self, i):
        self.page_watch.pack_forget()
        self.page_give.pack_forget()
        (self.page_watch if i == 0 else self.page_give).pack(fill="both", expand=True)

    # window behaviour (move / resize / minimize / maximize)
    def _start_move(self, e):
        self._dx, self._dy = e.x_root - self.winfo_x(), e.y_root - self.winfo_y()

    def _on_move(self, e):
        if not self._maxed:
            self.geometry("+%d+%d" % (e.x_root - self._dx, e.y_root - self._dy))

    def _start_resize(self, e):
        self._rs = (self.winfo_width(), self.winfo_height(), e.x_root, e.y_root)

    def _on_resize(self, e):
        if self._maxed:
            return
        w0, h0, x0, y0 = self._rs
        w = max(1000, w0 + e.x_root - x0)
        h = max(770, h0 + e.y_root - y0)
        self.geometry("%dx%d" % (w, h))

    def minimize(self):
        # A borderless window can't be minimized directly: give it a normal frame for a
        # moment, iconify it, and restore the borderless look when it comes back.
        self._min_state = "going"
        self.overrideredirect(False)
        self.after(100, self._do_iconify)

    def _do_iconify(self):
        self.iconify()
        self.after(400, self._set_iconic)

    def _set_iconic(self):
        if getattr(self, "_min_state", None) == "going":
            self._min_state = "iconic"

    def _on_map(self, e):
        if e.widget is self and getattr(self, "_min_state", None) == "iconic":
            self._min_state = None
            self.overrideredirect(True)
            self.after(30, self._fix_taskbar)

    def _fix_taskbar(self):
        """Show the borderless window in the Windows taskbar."""
        if sys.platform != "win32":
            return
        try:
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
            style = (style & ~0x00000080) | 0x00040000
            ctypes.windll.user32.SetWindowLongW(hwnd, -20, style)
            self.withdraw()
            self.after(10, self.deiconify)
        except Exception:  # noqa
            pass

    def _work_area(self):
        """Usable area (without taskbar) of the monitor the window is currently on."""
        x, y, w, h = 0, 0, self.winfo_screenwidth(), self.winfo_screenheight()
        if sys.platform == "win32":
            try:
                from ctypes import wintypes

                class MONITORINFO(ctypes.Structure):
                    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

                user32 = ctypes.windll.user32
                user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
                user32.MonitorFromPoint.restype = wintypes.HMONITOR
                user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
                cx = self.winfo_x() + self.winfo_width() // 2
                cy = self.winfo_y() + self.winfo_height() // 2
                mon = user32.MonitorFromPoint(wintypes.POINT(cx, cy), 2)  # nearest monitor
                info = MONITORINFO()
                info.cbSize = ctypes.sizeof(MONITORINFO)
                if user32.GetMonitorInfoW(mon, ctypes.byref(info)):
                    r = info.rcWork
                    x, y, w, h = r.left, r.top, r.right - r.left, r.bottom - r.top
            except Exception:  # noqa
                pass
        return x, y, w, h

    def toggle_max(self):
        if self._maxed:
            self.geometry(self._normal_geom)
            self._maxed = False
        else:
            self._normal_geom = self.geometry()
            x, y, w, h = self._work_area()
            self.geometry("%dx%d+%d+%d" % (w, h, x, y))
            self._maxed = True

    # ------------------------------------------------------ small popup
    def popup(self, title, text, error=False):
        d = tk.Toplevel(self)
        d.overrideredirect(True)
        d.configure(bg=BAD if error else PINK)
        inner = tk.Frame(d, bg=BASE)
        inner.pack(padx=2, pady=2)
        tk.Label(inner, text=title, bg=BASE, fg=BAD if error else FG,
                 font=F(12, True)).pack(padx=30, pady=(18, 4))
        tk.Label(inner, text=text, bg=BASE, fg=MUTED, font=F(10), wraplength=380,
                 justify="left").pack(padx=30)
        PillButton(inner, "OK", d.destroy, width=110, height=34, parent_bg=BASE).pack(pady=(14, 18))
        d.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() - d.winfo_width()) // 2
        y = self.winfo_y() + (self.winfo_height() - d.winfo_height()) // 2
        d.geometry("+%d+%d" % (x, y))
        d.transient(self)
        d.lift()
        try:
            d.grab_set()
        except tk.TclError:
            pass

    # ------------------------------------------------- WATCHTIME PAGE
    def _build_watch_page(self):
        p = self.page_watch
        top = tk.Frame(p, bg=BASE)
        top.pack(pady=(0, 4))

        # row 0: channel name + scrape button (Enter in the input also scrapes)
        tk.Label(top, text="Channel name:", bg=BASE, fg=FG, font=F(10, True), width=14,
                 anchor="w").grid(row=0, column=0, sticky="w", pady=6)
        self.channel_var = tk.StringVar()
        self.channel_input = PillEntry(top, textvariable=self.channel_var, width=500)
        self.channel_input.grid(row=0, column=1, padx=(0, 16), pady=6)
        self.channel_input.entry.bind("<Return>", lambda e: self.start_scrape())
        self.scrape_btn = PillButton(top, "Scrape watchtime", self.start_scrape,
                                     width=190, height=38)
        self.scrape_btn.grid(row=0, column=2, sticky="w")

        # row 1: JWT token + warning triangle
        tk.Label(top, text="JWT token:", bg=BASE, fg=FG, font=F(10, True), width=14,
                 anchor="w").grid(row=1, column=0, sticky="w", pady=6)
        self.token_var = tk.StringVar()
        PillEntry(top, textvariable=self.token_var, reveal=True, width=500).grid(
            row=1, column=1, padx=(0, 16), pady=6)
        f2 = tk.Frame(top, bg=BASE, width=240, height=44)
        f2.grid(row=1, column=2, sticky="w")
        f2.grid_propagate(False)
        tri = tk.Canvas(f2, width=24, height=22, bg=BASE, highlightthickness=0)
        tri.pack(side="left")
        tri.create_polygon(12, 2, 22, 20, 2, 20, fill=WARN, outline=WARN, width=2,
                           joinstyle="round")
        tri.create_text(12, 14, text="!", fill=BASE, font=F(9, True))
        tk.Label(f2, text="Only needed if the watchtime\nleaderboard is not public!",
                 bg=BASE, fg=WARN, font=F(9), justify="left",
                 anchor="w").pack(side="left", padx=8)

        # main panel
        panel = RoundPanel(p)
        panel.pack(fill="both", expand=True, padx=28, pady=(12, 12))
        inner = panel.inner
        bar = tk.Frame(inner, bg=PANEL)
        bar.pack(fill="x", pady=(0, 10))
        bar = tk.Frame(bar, bg=PANEL)
        bar.pack()
        tk.Label(bar, text="Search", bg=PANEL, fg=MUTED, font=F(10)).pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self.refresh())
        PillEntry(bar, textvariable=self.search_var, width=210, height=34,
                  parent_bg=PANEL, fill=FIELD).pack(side="left", padx=(8, 20))
        tk.Label(bar, text="Sort", bg=PANEL, fg=MUTED, font=F(10)).pack(side="left")
        self.sort_var = tk.StringVar(value=SORT_OPTIONS[0])
        cb = ttk.Combobox(bar, textvariable=self.sort_var, values=SORT_OPTIONS,
                          state="readonly", width=22)
        cb.pack(side="left", padx=8)
        cb.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
        self.count_var = tk.StringVar(value="0 users")
        tk.Label(bar, textvariable=self.count_var, bg=PANEL, fg=MUTED,
                 font=F(10)).pack(side="left", padx=(20, 0))

        wrap = tk.Frame(inner, bg=PANEL)
        wrap.pack(fill="both", expand=True)
        cols = ("rank", "user", "link", "time", "minutes")
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings", selectmode="browse")
        for c, t, w, a in (("rank", "#", 70, "center"), ("user", "Username", 300, "w"),
                           ("link", "Twitch", 80, "center"),
                           ("time", "Watchtime", 150, "center"),
                           ("minutes", "Minutes", 110, "center")):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor=a, stretch=(c == "user"))
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("alt", background=ROW_ALT)
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<Motion>", self._on_tree_motion)
        self.bind_all("<Button-1>", self._deselect_on_outside_click, add="+")

        # bottom row: save + load on the left, progress next to them
        bottom = tk.Frame(p, bg=BASE)
        bottom.pack(fill="x", padx=28, pady=(0, 24))
        PillButton(bottom, "Save snapshot", self.save_snapshot, width=150, height=40,
                   **SECONDARY).pack(side="left")
        PillButton(bottom, "Load snapshot", self.load_snapshot, width=150, height=40,
                   **SECONDARY).pack(side="left", padx=(10, 0))
        mid = tk.Frame(bottom, bg=BASE)
        mid.pack(side="left", fill="x", expand=True, padx=(20, 24))
        self.progress = ttk.Progressbar(mid, mode="determinate")
        self.progress.pack(fill="x", pady=(4, 2))
        self.status_var = tk.StringVar(value="Ready.")
        tk.Label(mid, textvariable=self.status_var, bg=BASE, fg=MUTED, font=F(9),
                 anchor="w").pack(fill="x")

    def start_scrape(self):
        if not self.scrape_btn.enabled:
            return
        token = self.token_var.get().strip()
        channel = self.channel_var.get().strip()
        if not token and not channel:
            self.popup("Missing info",
                       "Enter a channel name (token optional for public leaderboards), "
                       "or just your JWT token to scrape your own channel.", error=True)
            return
        self.scrape_btn.set_enabled(False)
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.status_var.set("Connecting...")
        threading.Thread(target=scrape_worker, args=(token, channel, self.q),
                         daemon=True).start()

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
                    self.status_var.set("Done - %d users scraped." % len(users))
                    self.scrape_btn.set_enabled(True)
                    self.refresh()
                elif kind == "error":
                    self.progress.stop()
                    self.progress.configure(mode="determinate", value=0)
                    self.status_var.set("Error.")
                    self.scrape_btn.set_enabled(True)
                    self.popup("Scrape failed", msg[1], error=True)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def rows(self):
        q = self.search_var.get().strip().lower()
        items = [(n, v) for n, v in self.current.items() if q in n]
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
        else:
            items.sort(key=lambda x: (-len(x[0]), x[0]))
        return items

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        items = self.rows()
        for i, (name, mins) in enumerate(items, 1):
            self.tree.insert("", "end", iid=name,
                             values=(i, name, "\u2197", fmt(mins), int(round(mins))),
                             tags=("alt",) if i % 2 == 0 else ())
        self.count_var.set("%d users" % len(items))

    def _on_tree_click(self, e):
        tree = self.tree
        if tree.identify_region(e.x, e.y) in ("heading", "separator"):
            return None
        row = tree.identify_row(e.y)           # row id = the username
        if row and tree.identify_column(e.x) == "#3":      # pop-out column
            webbrowser.open("https://twitch.tv/" + urllib.parse.quote(row, safe=""))
            return "break"
        if not row:                                         # click on empty space
            tree.selection_remove(*tree.selection())
            return "break"
        if row in tree.selection():                         # click on selected row again
            tree.selection_remove(row)
            return "break"
        return None

    def _on_tree_motion(self, e):
        over = (self.tree.identify_region(e.x, e.y) == "cell"
                and self.tree.identify_column(e.x) == "#3")
        self.tree.configure(cursor="hand2" if over else "")

    def _deselect_on_outside_click(self, e):
        if e.widget is self.tree or isinstance(e.widget, ttk.Scrollbar):
            return
        if self.tree.selection():
            self.tree.selection_remove(*self.tree.selection())

    # snapshots
    def save_snapshot(self):
        if not self.current:
            self.popup("Nothing to save", "Scrape or load data first.")
            return
        default = "watchtime_%s.json" % datetime.now().strftime("%Y-%m-%d_%H-%M")
        path = filedialog.asksaveasfilename(defaultextension=".json", initialfile=default,
                                            filetypes=[("Snapshot", "*.json")])
        if not path:
            return
        ordered = dict(sorted(self.current.items(), key=lambda x: (-x[1], x[0])))
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"created": datetime.now().isoformat(timespec="seconds"),
                       "channel": self.channel_var.get().strip(),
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
            self.popup("Invalid file", "Could not read snapshot:\n%s" % e, error=True)
            return None

    def load_snapshot(self):
        res = self._read_snapshot()
        if res:
            self.current, created = res
            self.status_var.set("Loaded snapshot from %s (%d users)." % (created, len(self.current)))
            self.refresh()

    # -------------------------------------------------- GIVEAWAY PAGE
    def _build_giveaway_page(self):
        p = self.page_give
        p.columnconfigure(0, weight=0, minsize=410)
        p.columnconfigure(1, weight=1)
        p.rowconfigure(0, weight=1)

        # ---- left: snapshots + conditions
        left = RoundPanel(p)
        left.grid(row=0, column=0, sticky="nsew", padx=(28, 8), pady=(0, 24))
        L = left.inner

        def section(text):
            tk.Label(L, text=text, bg=PANEL, fg=PINK, font=F(9, True)).pack(pady=(10, 4))

        section("1 \u00b7 SNAPSHOTS")
        r1 = tk.Frame(L, bg=PANEL)
        r1.pack()
        PillButton(r1, "Load start snapshot", self.load_start, width=190, height=34,
                   **SECONDARY, parent_bg=PANEL).pack(side="left")
        self.start_lbl = tk.Label(L, text="Start: not loaded", bg=PANEL, fg=MUTED,
                                  font=F(9), anchor="w")
        self.start_lbl.configure(anchor="center")
        self.start_lbl.pack(fill="x", pady=(2, 6))
        r2 = tk.Frame(L, bg=PANEL)
        r2.pack()
        PillButton(r2, "Load end snapshot", self.load_end, width=170, height=34,
                   **SECONDARY, parent_bg=PANEL).pack(side="left")
        PillButton(r2, "Use scraped data", self.use_current_as_end, width=150, height=34,
                   **SECONDARY, parent_bg=PANEL).pack(side="left", padx=8)
        self.end_lbl = tk.Label(L, text="End: not loaded", bg=PANEL, fg=MUTED, font=F(9),
                                anchor="w")
        self.end_lbl.configure(anchor="center")
        self.end_lbl.pack(fill="x", pady=(2, 0))

        section("2 \u00b7 CONDITIONS")
        r3 = tk.Frame(L, bg=PANEL)
        r3.pack()
        tk.Label(r3, text="Hours needed", bg=PANEL, fg=FG, font=F(10)).pack(side="left")
        self.hours_var = tk.StringVar(value="4")
        PillEntry(r3, textvariable=self.hours_var, width=80, height=34, parent_bg=PANEL,
                  fill=FIELD).pack(side="left", padx=10)
        tk.Label(r3, text="gained since start", bg=PANEL, fg=MUTED,
                 font=F(9)).pack(side="left")
        self.mode_seg = Segmented(L, ["Single entry", "Multiple entries"],
                                  self._update_mode_hint, width=350, height=38, parent_bg=PANEL)
        self.mode_seg.pack(pady=(10, 4))
        self.mode_hint = tk.Label(L, text="", bg=PANEL, fg=MUTED, font=F(9), wraplength=350,
                                  justify="left", anchor="w")
        self.mode_hint.configure(anchor="center", justify="center")
        self.mode_hint.pack(fill="x")
        r4 = tk.Frame(L, bg=PANEL)
        r4.pack(pady=(10, 0))
        tk.Label(r4, text="Max entries per person", bg=PANEL, fg=FG,
                 font=F(10)).pack(side="left")
        self.cap_var = tk.StringVar()
        PillEntry(r4, textvariable=self.cap_var, width=80, height=34, parent_bg=PANEL,
                  fill=FIELD).pack(side="left", padx=10)
        tk.Label(r4, text="(optional)", bg=PANEL, fg=MUTED, font=F(9)).pack(side="left")
        tk.Label(L, text="Names not in start snapshot", bg=PANEL, fg=FG,
                 font=F(10)).pack(pady=(10, 2))
        self.new_seg = Segmented(L, ["Auto-check", "Exclude"], self._update_new_hint,
                                 width=350, height=34, parent_bg=PANEL)
        self.new_seg.pack()
        self.new_hint = tk.Label(L, text="", bg=PANEL, fg=MUTED, font=F(9), wraplength=350,
                                 justify="center")
        self.new_hint.pack(fill="x")
        self._update_new_hint(0)
        tk.Label(L, text="Exclude names", bg=PANEL, fg=FG, font=F(10)).pack(pady=(10, 2))
        self.excl_var = tk.StringVar()
        PillEntry(L, textvariable=self.excl_var, width=350, height=34, parent_bg=PANEL,
                  fill=FIELD).pack(fill="x")
        tk.Label(L, text="comma separated, e.g. your own name, bots", bg=PANEL, fg=MUTED,
                 font=F(9)).pack(pady=(2, 0))
        tk.Label(L, text="Follow status, follow length and chat messages need a Twitch "
                         "login and are planned for later.", bg=PANEL, fg=MUTED, font=F(9),
                 wraplength=350, justify="center", anchor="center").pack(fill="x", pady=(12, 0))
        PillButton(L, "Build entry list", self.build_entries, width=350, height=40,
                   parent_bg=PANEL).pack(side="bottom", pady=(10, 0))
        self._update_mode_hint(0)

        # ---- right: wheel + winners, entries list
        right = tk.Frame(p, bg=BASE)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 28), pady=(0, 24))

        draw = RoundPanel(right)
        draw.configure(height=372)
        draw.pack(fill="x")
        D = draw.inner
        D.columnconfigure(1, weight=1)
        self.wheel = tk.Canvas(D, width=310, height=330, bg=PANEL, highlightthickness=0, bd=0)
        self.wheel.grid(row=0, column=0, rowspan=2, sticky="n")
        side = tk.Frame(D, bg=PANEL)
        side.grid(row=0, column=1, sticky="nsew", padx=(14, 0))
        rw = tk.Frame(side, bg=PANEL)
        rw.pack()
        tk.Label(rw, text="Winners to draw", bg=PANEL, fg=FG, font=F(10)).pack(side="left")
        self.nwin_var = tk.StringVar(value="3")
        PillEntry(rw, textvariable=self.nwin_var, width=64, height=32, parent_bg=PANEL,
                  fill=FIELD).pack(side="left", padx=10)
        self.summary_var = tk.StringVar(value="Build the entry list first.")
        tk.Label(side, textvariable=self.summary_var, bg=PANEL, fg=MUTED, font=F(9),
                 anchor="center", wraplength=260, justify="center").pack(fill="x", pady=(8, 2))
        tk.Label(side, text="WINNERS", bg=PANEL, fg=PINK, font=F(9, True)).pack(pady=(6, 2))
        self.winners_var = tk.StringVar(value="-")
        tk.Label(side, textvariable=self.winners_var, bg=PANEL, fg=FG, font=F(11, True),
                 anchor="n", justify="center", height=4).pack(fill="x")
        self.spin_btn = PillButton(side, "Spin the wheel", self.spin, width=250, height=38,
                                   parent_bg=PANEL)
        self.spin_btn.pack(pady=(6, 6))
        self.instant_btn = PillButton(side, "Draw all instantly", self.draw_instant, width=250,
                                      height=34, **SECONDARY, parent_bg=PANEL)
        self.instant_btn.pack(pady=(0, 6))
        r5 = tk.Frame(side, bg=PANEL)
        r5.pack()
        PillButton(r5, "Reset draw", self.reset_draw, width=120, height=32, **SECONDARY, parent_bg=PANEL).pack(side="left", padx=(0, 10))
        PillButton(r5, "Copy list", self.copy_list, width=120, height=32, **SECONDARY, parent_bg=PANEL).pack(side="left")
        self.wheel_note = tk.Label(D, text="", bg=PANEL, fg=MUTED, font=F(8),
                                   anchor="center", wraplength=560, justify="center")
        self.wheel_note.grid(row=2, column=0, columnspan=2, sticky="ew")

        entries = RoundPanel(right)
        entries.pack(fill="both", expand=True, pady=(12, 0))
        E = entries.inner
        wrap = tk.Frame(E, bg=PANEL)
        wrap.pack(fill="both", expand=True)
        self.etree = ttk.Treeview(wrap, columns=("user", "gained", "entries"),
                                  show="headings", selectmode="browse", height=4)
        for c, t, w, a in (("user", "Qualified user", 260, "w"), ("gained", "Gained", 120, "center"),
                           ("entries", "Entries", 90, "center")):
            self.etree.heading(c, text=t)
            self.etree.column(c, width=w, anchor=a, stretch=(c == "user"))
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.etree.yview)
        self.etree.configure(yscrollcommand=sb.set)
        self.etree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        self._wheel_placeholder()

    # ---- giveaway: data
    def load_start(self):
        res = self._read_snapshot()
        if res:
            self.start_data, created = res
            self.start_lbl.configure(text="Start: %s (%d users)" % (created, len(self.start_data)),
                                     fg=GOOD)

    def load_end(self):
        res = self._read_snapshot()
        if res:
            self.end_data, created = res
            self.end_lbl.configure(text="End: %s (%d users)" % (created, len(self.end_data)),
                                   fg=GOOD)

    def use_current_as_end(self):
        if not self.current:
            self.popup("No data", "Scrape or load data in the Watchtime tab first.")
            return
        self.end_data = dict(self.current)
        self.end_lbl.configure(text="End: data from Watchtime tab (%d users)" % len(self.end_data),
                               fg=GOOD)

    def _update_mode_hint(self, index):
        if index == 0:
            self.mode_hint.configure(
                text="Everyone who reached the hours gets exactly 1 entry.")
        else:
            self.mode_hint.configure(
                text="1 entry per full block of hours. Example with 4 hours: 12h = 3 entries, "
                     "24h = 6 entries.")

    def _update_new_hint(self, index):
        if index == 0:
            self.new_hint.configure(
                text="Allowed only if their total watchtime is not more than the streams of "
                     "this period (found automatically). Blocks renamed accounts with big totals.")
        else:
            self.new_hint.configure(
                text="Anyone not in the start snapshot gets no entries "
                     "(strictest, safest against renamed accounts).")

    @staticmethod
    def _compute_entries(start, end, unit, multiple, cap, excluded, strict):
        """Returns (rows, blocked, stream_min). rows = [(name, gained_min, entries)]."""
        # Everyone who is in BOTH snapshots can be measured properly. The most any of them
        # gained equals the stream time of the period (+10 min: watchtime counts in 10 min steps).
        known = [m - start[n] for n, m in end.items() if n in start]
        stream_min = (max(known) if known else 0) + 10
        rows, blocked = [], []
        for name, mins in end.items():
            if name in excluded:
                continue
            if name in start:
                gained = mins - start[name]
            else:
                # New name: no starting value, so its whole watchtime would count as "gained".
                # Renamed accounts look exactly like this, so it gets checked.
                if mins + 1e-6 >= unit and (strict or mins > stream_min):
                    blocked.append((name, mins))
                    continue
                gained = mins
            if gained + 1e-6 < unit:
                continue
            entries = max(1, int(gained // unit + 1e-6)) if multiple else 1
            if cap:
                entries = min(entries, cap)
            rows.append((name, gained, entries))
        rows.sort(key=lambda r: (-r[1], r[0]))
        return rows, blocked, stream_min

    def build_entries(self):
        if not self.start_data or not self.end_data:
            self.popup("Snapshots missing",
                       "Load the start snapshot and the end snapshot (or use the scraped data) first.",
                       error=True)
            return
        try:
            hours = float(self.hours_var.get().replace(",", "."))
            if hours <= 0:
                raise ValueError
        except ValueError:
            self.popup("Invalid hours", "Enter the needed hours as a number, e.g. 4.", error=True)
            return
        cap = None
        if self.cap_var.get().strip():
            try:
                cap = int(self.cap_var.get().strip())
                if cap < 1:
                    raise ValueError
            except ValueError:
                self.popup("Invalid max entries", "Enter a whole number or leave it empty.",
                           error=True)
                return
        excluded = {n.strip().lower().lstrip("@") for n in self.excl_var.get().split(",")
                    if n.strip()}
        strict = self.new_seg.index == 1
        rows, blocked, stream_min = self._compute_entries(
            self.start_data, self.end_data, hours * 60, self.mode_seg.index == 1, cap,
            excluded, strict)
        self.entrants = rows
        self.etree.delete(*self.etree.get_children())
        ncols = len(self.etree["columns"])
        for name, gained, entries in rows:
            note = "\u26a0 new name" if name not in self.start_data else ""
            self.etree.insert("", "end", values=(name, fmt(gained), entries, note)[:ncols])
        self.reset_draw()
        if blocked:
            blocked.sort(key=lambda x: -x[1])
            shown = ", ".join("%s (%s)" % (n, fmt(m)) for n, m in blocked[:5])
            more = " and %d more" % (len(blocked) - 5) if len(blocked) > 5 else ""
            if strict:
                why = "New names are excluded (your setting)."
            else:
                why = ("Their total watchtime is more than all streams of this period "
                       "(about %s), so it can't be new - likely renamed accounts or "
                       "watchtime that was added." % fmt(stream_min - 10))
            self.popup("New names not counted",
                       "%d new names were left out.\n%s\n%s%s" % (len(blocked), why, shown, more))

    # ---- giveaway: draw logic
    def _n_winners(self):
        try:
            return max(1, int(self.nwin_var.get().strip()))
        except ValueError:
            return 3

    def reset_draw(self):
        if self.spinning:
            return
        self.pool = [(n, e) for n, _g, e in self.entrants]
        self.winners = []
        self._update_draw_labels()
        self._wheel_preview()

    def _update_draw_labels(self):
        if not self.entrants:
            self.summary_var.set("Nobody qualified with these conditions.")
        else:
            self.summary_var.set("%d people left \u00b7 %d entries in the pool"
                                 % (len(self.pool), sum(e for _n, e in self.pool)))
        self.winners_var.set("\n".join("%d.  %s" % (i, n) for i, n in enumerate(self.winners, 1))
                             or "-")

    def _pick_index(self):
        weights = [e for _n, e in self.pool]
        return self.rng.choices(range(len(self.pool)), weights=weights, k=1)[0]

    def _slices_for(self, idx):
        if len(self.pool) <= WHEEL_MAX:
            self.wheel_note.configure(text="Slice size = number of entries.")
            return list(self.pool), idx
        others = [i for i in range(len(self.pool)) if i != idx]
        sample = self.rng.sample(others, WHEEL_MAX - 1) + [idx]
        self.rng.shuffle(sample)
        self.wheel_note.configure(
            text="Too many names for the wheel: it shows %d of %d names (visual only). "
                 "The winner is drawn fairly from all entries." % (WHEEL_MAX, len(self.pool)))
        return [(self.pool[i][0], 1) for i in sample], sample.index(idx)

    def _can_draw(self):
        if self.spinning:
            return False
        if not self.pool:
            self.popup("Nothing to draw", "Build the entry list first (or everyone already won).")
            return False
        if len(self.winners) >= self._n_winners():
            self.popup("Draw finished",
                       "All winners were drawn. Press 'Reset draw' to start again.")
            return False
        return True

    def spin(self):
        if not self._can_draw():
            return
        idx = self._pick_index()
        slices, widx = self._slices_for(idx)
        self._wheel_setup(slices)
        frac = self.rng.uniform(0.15, 0.85)
        t = self.wheel_starts[widx] + self.wheel_spans[widx] * frac
        target = (90 - t) % 360
        start = self.rot % 360
        total = 360 * self.rng.randint(5, 7) + ((target - start) % 360)
        self.spinning = True
        self.spin_btn.set_enabled(False)
        self.instant_btn.set_enabled(False)
        t0, dur = time.perf_counter(), 5.5

        def step():
            p = min(1.0, (time.perf_counter() - t0) / dur)
            e = 1 - (1 - p) ** 3
            self._wheel_rotate(start + total * e)
            if p < 1:
                self.after(16, step)
            else:
                self.rot = (start + total) % 360
                self.winners.append(self.pool.pop(idx)[0])
                self.spinning = False
                self.spin_btn.set_enabled(True)
                self.instant_btn.set_enabled(True)
                self._update_draw_labels()

        step()

    def draw_instant(self):
        if not self._can_draw():
            return
        while self.pool and len(self.winners) < self._n_winners():
            idx = self._pick_index()
            self.winners.append(self.pool.pop(idx)[0])
        self._update_draw_labels()
        self._wheel_preview()

    def copy_list(self):
        if not self.entrants:
            self.popup("Nothing to copy", "Build the entry list first.")
            return
        lines = []
        for name, _g, entries in self.entrants:
            lines += [name] * entries
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))
        self.summary_var.set("Copied %d lines (one per entry) to the clipboard." % len(lines))

    # ---- wheel drawing
    def _wheel_placeholder(self):
        c = self.wheel
        c.delete("all")
        c.create_oval(WCX - WR, WCY - WR, WCX + WR, WCY + WR, fill=FIELD, outline=LINE, width=3)
        c.create_text(WCX, WCY, text="Build the entry list\nto fill the wheel", fill=MUTED,
                      font=F(11, True), justify="center")
        c.create_polygon(WCX - 14, 4, WCX + 14, 4, WCX, 34, fill="white", outline=PINK, width=2)
        self.wheel_slices, self.wheel_arcs, self.wheel_texts = [], [], []

    def _wheel_preview(self):
        if not self.pool:
            self._wheel_placeholder()
            return
        if len(self.pool) <= WHEEL_MAX:
            slices = list(self.pool)
            self.wheel_note.configure(text="Slice size = number of entries.")
        else:
            sample = self.rng.sample(range(len(self.pool)), WHEEL_MAX)
            slices = [(self.pool[i][0], 1) for i in sample]
            self.wheel_note.configure(
                text="Too many names for the wheel: it shows %d of %d names (visual only). "
                     "The winner is drawn fairly from all entries." % (WHEEL_MAX, len(self.pool)))
        self._wheel_setup(slices)

    def _wheel_setup(self, slices):
        c = self.wheel
        c.delete("all")
        self.wheel_slices = slices
        total = float(sum(w for _n, w in slices)) or 1.0
        self.wheel_starts, self.wheel_spans = [], []
        a = 0.0
        for _n, w in slices:
            span = 360.0 * w / total
            self.wheel_starts.append(a)
            self.wheel_spans.append(span)
            a += span
        self.wheel_arcs, self.wheel_texts = [], []
        for i, (name, _w) in enumerate(slices):
            col = WHEEL_COLORS[i % len(WHEEL_COLORS)]
            if len(slices) == 1:
                arc = c.create_oval(WCX - WR, WCY - WR, WCX + WR, WCY + WR, fill=col,
                                    outline=BASE, width=2)
            else:
                arc = c.create_arc(WCX - WR, WCY - WR, WCX + WR, WCY + WR, start=0,
                                   extent=max(self.wheel_spans[i] - 0.01, 0.01), fill=col,
                                   outline=BASE, width=2, style="pieslice")
            self.wheel_arcs.append(arc)
            txt = None
            if self.wheel_spans[i] >= 9:
                label = name if len(name) <= 13 else name[:12] + "\u2026"
                txt = c.create_text(WCX, WCY, text=label, fill="white", angle=0,
                                    font=F(9 if self.wheel_spans[i] >= 14 else 8, True))
            self.wheel_texts.append(txt)
        c.create_oval(WCX - 22, WCY - 22, WCX + 22, WCY + 22, fill=BASE, outline=PINK, width=3)
        c.create_polygon(WCX - 14, 4, WCX + 14, 4, WCX, 36, fill="white", outline=PINK, width=2)
        self._wheel_rotate(self.rot)

    def _wheel_rotate(self, rot):
        c = self.wheel
        n = len(self.wheel_slices)
        for i, arc in enumerate(self.wheel_arcs):
            if n > 1:
                c.itemconfigure(arc, start=(rot + self.wheel_starts[i]) % 360)
            t = self.wheel_texts[i]
            if t:
                m = rot + self.wheel_starts[i] + self.wheel_spans[i] / 2.0
                rad = math.radians(m)
                r = WR * 0.62
                x, y = WCX + r * math.cos(rad), WCY - r * math.sin(rad)
                ang = m if math.cos(rad) >= 0 else m + 180
                c.coords(t, x, y)
                c.itemconfigure(t, angle=ang % 360)


if __name__ == "__main__":
    App().mainloop()
