"""Batsy Space: everything Batsy is doing and every control, on one screen (the same as the Mac app's).

Opens when the mouse rests in the top-right corner of a screen (Settings → Privacy can turn that off), from the tray,
or with its shortcut (Ctrl+Alt+B). Esc, or a click on the dark background, closes it. Owner only: a friend's PC
doesn't get it (it shows the owner's machines, printer and company)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import io
import logging
import threading
import time
import tkinter as tk

from batsywin import client, config, ui, winapi

log = logging.getLogger("batsy.space")

# the Space is always dark, like the Mac's
SCREEN, CARD, CARD2, LINE, FG, DIM, FAINT = "#121214", "#232326", "#2e2e32", "#34343a", "#ffffff", "#a1a1aa", "#6b6b74"
TINT = {"batsy": "#8c85a0", "today": "#ff453a", "printer": "#ff9500", "music": "#30d158", "room": "#ffcc00",
        "machines": "#0a84ff", "recent": "#bf5af2", "company": "#5e5ce6"}
F = ui.FONT


def font(size: int, bold: bool = False):
    return (F, size, "bold") if bold else (F, size)


def _ago(t: float) -> str:
    s = time.time() - t
    return "now" if s < 60 else f"{int(s / 60)}m" if s < 3600 else f"{int(s / 3600)}h" if s < 86400 else f"{int(s / 86400)}d"


def _clock(t: float) -> str:
    lt = time.localtime(t)
    return time.strftime("%H:%M" if time.strftime("%x", lt) == time.strftime("%x") else "%a %H:%M", lt)


def _dur(s: float) -> str:
    m = int(s / 60)
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{max(m, 1)} min"


def _rupees(v) -> str:
    v = round(float(v or 0))
    s = str(abs(v))
    if len(s) > 3:  # Indian grouping: 1,23,456
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join(([head] if head else []) + parts) + "," + tail
    return ("-" if v < 0 else "") + "₹" + s


def _mouse_down() -> bool:
    return bool(winapi.IS_WIN and ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)


def _cursor() -> tuple[int, int]:
    if not winapi.IS_WIN:
        return -1, -1
    pt = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


class Space:
    def __init__(self):
        self.w: tk.Toplevel | None = None
        self.status: dict = {}
        self.shop: dict = {}
        self.orders: list = []
        self.camera = None          # ImageTk.PhotoImage of the printer camera
        self.shop_at = 0.0
        self.connected = True
        self.toast = ""
        self.reply = ""
        self.busy = False
        self.confirm_cancel = False
        self.confirm_print: int | None = None
        self.poll_job = None
        self.cards: dict[str, tk.Frame] = {}
        # the hot corner
        self.corner_since = 0.0
        self.armed = True
        ui.root.after(500, self._corner)

    # --- showing ----------------------------------------------------------------------------------------------------
    @property
    def visible(self) -> bool:
        return self.w is not None and self.w.winfo_exists() and self.w.state() != "withdrawn"

    def toggle(self):
        self.hide() if self.visible else self.show()

    def show(self):
        if client.friend():
            return
        if self.w is None or not self.w.winfo_exists():
            self._build()
        l, t, r, b = winapi.monitor_at_mouse(work=False)
        self.w.geometry(f"{r - l}x{b - t}+{l}+{t}")
        self.toast, self.confirm_cancel, self.confirm_print = "", False, None
        self.w.deiconify()
        self.w.lift()
        winapi.bring_to_front(self.w)
        self.w.after(60, lambda: (self.w.focus_force(), self.entry.focus_set()))
        self._render()
        self._fetch()

    def hide(self):
        if self.poll_job:
            ui.root.after_cancel(self.poll_job)
            self.poll_job = None
        if self.w is not None and self.w.winfo_exists():
            self.w.withdraw()

    def _corner(self):
        """Rest the mouse in a screen's top-right corner a moment: the Space opens. Leave the corner to arm it again."""
        try:
            if config.get("space_corner") and not client.friend():
                x, y = _cursor()
                l, t, r, b = winapi.monitor_at_mouse(work=False)
                inside = x >= r - 3 and y <= t + 2
                if not inside:
                    self.corner_since, self.armed = 0.0, True
                elif self.armed and not _mouse_down():
                    self.corner_since = self.corner_since or time.time()
                    if time.time() - self.corner_since >= 0.18:
                        self.armed, self.corner_since = False, 0.0
                        if not self.visible:
                            self.show()
        except Exception as e:
            log.debug("corner: %s", e)
        ui.root.after(80, self._corner)

    # --- the window -------------------------------------------------------------------------------------------------
    def _build(self):
        w = self.w = tk.Toplevel(ui.root)
        w.withdraw()
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        try:
            w.attributes("-alpha", 0.97)
        except tk.TclError:
            pass
        w.configure(bg=SCREEN)
        w.bind("<Escape>", lambda e: self.hide())
        w.bind("<Button-1>", lambda e: self.hide() if e.widget is w or e.widget is self.page_bg else None)
        self.page_bg = tk.Frame(w, bg=SCREEN)
        self.page_bg.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.page_bg.bind("<Button-1>", lambda e: self.hide())
        page = self.page = tk.Frame(w, bg=SCREEN)
        page.place(relx=0.5, rely=0.5, anchor="center", relwidth=0.88)

        # header: the date and time, Batsy's state
        top = tk.Frame(page, bg=SCREEN)
        top.pack(fill="x")
        left = tk.Frame(top, bg=SCREEN)
        left.pack(side="left")
        self.date_lbl = tk.Label(left, bg=SCREEN, fg=DIM, font=font(11, True))
        self.date_lbl.pack(anchor="w")
        self.time_lbl = tk.Label(left, bg=SCREEN, fg=FG, font=font(32, True))
        self.time_lbl.pack(anchor="w")
        pill = tk.Frame(top, bg=CARD, padx=12, pady=5)
        pill.pack(side="right", anchor="s", pady=(0, 6))
        self.state_dot = tk.Label(pill, text="●", bg=CARD, fg=DIM, font=font(9))
        self.state_dot.pack(side="left", padx=(0, 6))
        self.state_lbl = tk.Label(pill, bg=CARD, fg=FG, font=font(10, True))
        self.state_lbl.pack(side="left")
        self._tick()

        # ask box
        box = tk.Frame(page, bg=CARD2, highlightthickness=1, highlightbackground=LINE)
        box.pack(fill="x", pady=(12, 8))
        tk.Label(box, text="🦇", bg=CARD2, fg=FG, font=font(14)).pack(side="left", padx=(14, 6))
        self.entry = tk.Entry(box, bg=CARD2, fg=FG, insertbackground=FG, relief="flat", font=font(14),
                              highlightthickness=0)
        self.entry.pack(side="left", fill="x", expand=True, pady=12, padx=(0, 14))
        self.entry.bind("<Return>", lambda e: self.ask())
        self.entry.bind("<Escape>", lambda e: self.hide())
        chips = tk.Frame(page, bg=SCREEN)
        chips.pack(fill="x")
        for label in ("Research ", "Remind me to ", "Play ", "Find the file ", "Print ", "What's my status?"):
            b = tk.Label(chips, text=label.strip(), bg=CARD, fg=FG, font=font(9, True), padx=11, pady=4, cursor="hand2")
            b.pack(side="left", padx=(0, 6))
            b.bind("<Button-1>", lambda e, p=label: self._chip(p))
        self.last_lbl = tk.Label(page, bg=SCREEN, fg=DIM, font=font(9), anchor="w", justify="left")
        self.last_lbl.pack(fill="x", pady=(6, 10))

        # the cards: four columns, then the company across the bottom
        grid = tk.Frame(page, bg=SCREEN)
        grid.pack(fill="x")
        cols = [tk.Frame(grid, bg=SCREEN) for _ in range(4)]
        for i, c in enumerate(cols):
            grid.columnconfigure(i, weight=1, uniform="col")
            c.grid(row=0, column=i, sticky="new", padx=(0 if i == 0 else 7, 0 if i == 3 else 7))
        for col, names in zip(cols, (("batsy", "room", "recent"), ("printer", "music"), ("machines",), ("today",))):
            for n in names:
                self.cards[n] = self._card(col, n)
        self.cards["company"] = self._card(page, "company", pady=(14, 0))
        foot = tk.Frame(page, bg=SCREEN)
        foot.pack(fill="x", pady=(10, 0))
        self.toast_lbl = tk.Label(foot, bg=SCREEN, fg=DIM, font=font(9), anchor="w")
        self.toast_lbl.pack(side="left")
        tk.Label(foot, text="Esc to close", bg=SCREEN, fg=FAINT, font=font(9)).pack(side="right")

    def _card(self, parent, name: str, pady=(0, 14)) -> tk.Frame:
        titles = {"batsy": ("Batsy", "≡"), "room": ("Room", "💡"), "recent": ("Recent", "🔔"), "printer": ("Printer", "▣"),
                  "music": ("Music", "♪"), "machines": ("Machines", "▭"), "today": ("Today", "☰"),
                  "company": ("Company", "▦")}
        title, glyph = titles[name]
        outer = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        outer.pack(fill="x", pady=pady)
        head = tk.Frame(outer, bg=CARD)
        head.pack(fill="x", padx=14, pady=(12, 8))
        tk.Label(head, text=glyph, bg=TINT[name], fg="#ffffff", font=font(9, True), width=2).pack(side="left")
        tk.Label(head, text=title, bg=CARD, fg=FG, font=font(10, True)).pack(side="left", padx=(8, 0))
        body = tk.Frame(outer, bg=CARD)
        body.pack(fill="x", padx=14, pady=(0, 12))
        return body

    def _tick(self):
        if self.w is None or not self.w.winfo_exists():
            return
        self.date_lbl.config(text=time.strftime("%A, %d %B").replace(" 0", " "))
        self.time_lbl.config(text=time.strftime("%H:%M"))
        self.w.after(1000, self._tick)

    # --- data -------------------------------------------------------------------------------------------------------
    def _fetch(self):
        def go():
            st = None
            try:
                st = client.call("/api/status", timeout=15)
            except Exception:
                pass
            shop = orders = None
            if time.time() - self.shop_at > 6:  # the company changes slowly
                self.shop_at = time.time()
                try:
                    shop = client.call("/api/shop/overview", timeout=15)
                    orders = client.call("/api/shop/orders?limit=40", timeout=15).get("orders")
                except Exception:
                    pass
            cam = None
            try:
                import urllib.request

                with urllib.request.urlopen(client.url("/api/camera/frame"), timeout=8) as r:
                    if r.status == 200:
                        cam = r.read()
            except Exception:
                pass
            ui.call(self._got, st, shop, orders, cam)

        threading.Thread(target=go, daemon=True).start()
        self.poll_job = ui.root.after(2000, self._fetch) if self.visible else None

    def _got(self, st, shop, orders, cam):
        self.connected = st is not None
        if st:
            self.status = st
        if shop:
            self.shop = shop
        if orders is not None:
            self.orders = [o for o in orders if o.get("status") not in ("delivered", "cancelled")]
        if cam:
            try:
                from PIL import Image, ImageTk

                img = Image.open(io.BytesIO(cam)).convert("RGB")
                img.thumbnail((112, 84))
                self.camera = ImageTk.PhotoImage(img)
            except Exception as e:
                log.debug("camera: %s", e)
        if self.visible:
            self._render()

    def run(self, path: str, body: dict):
        """A control: what Batsy said shows in the bottom line."""
        def go():
            try:
                say = client.call(path, "POST", body, timeout=30).get("say") or "Done."
            except Exception as e:
                say = str(e)
            ui.call(self._toast, say)
            time.sleep(0.6)
            self.shop_at = 0
            ui.call(self._fetch_once)

        threading.Thread(target=go, daemon=True).start()

    def _fetch_once(self):
        job, self.poll_job = self.poll_job, None
        if job:
            ui.root.after_cancel(job)
        self._fetch()

    def _toast(self, text: str):
        self.toast = text
        if self.visible:
            self.toast_lbl.config(text=text[:160])

    def ask(self):
        text = self.entry.get().strip()
        if not text or self.busy:
            return
        self.busy, self.reply = True, ""
        self._render()

        def go():
            try:
                say = client.ask(text)
            except Exception as e:
                say = str(e)
            ui.call(done, say)

        def done(say):
            self.busy, self.reply = False, say
            self.entry.delete(0, "end")
            self._render()

        threading.Thread(target=go, daemon=True).start()

    def _chip(self, p: str):
        self.entry.delete(0, "end")
        self.entry.insert(0, p)
        self.entry.focus_set()
        self.entry.icursor("end")
        if p.endswith("?"):
            self.ask()

    # --- drawing ----------------------------------------------------------------------------------------------------
    def _render(self):
        s = self.status
        b = s.get("batsy") or {}
        st, status = b.get("state") or "", b.get("status") or ""
        bits = ["Batsy · " + (status or st or "connected")] if self.connected else ["Can't reach the laptop"]
        if b.get("voice_muted"):
            bits.append("muted")
        if b.get("listening_paused"):
            bits.append("mic off")
        dot = {"listening": "#ff453a", "thinking": "#ffd60a", "speaking": "#30d158"}.get(st, "#8e8e93")
        self.state_dot.config(fg=dot if self.connected else "#ff9f0a")
        self.state_lbl.config(text=" · ".join(bits), fg=FG if self.connected else "#ff9f0a")
        if self.busy:
            self.last_lbl.config(text="Thinking…", fg=DIM)
        elif self.reply:
            self.last_lbl.config(text=ui.plain(self.reply)[:400], fg=FG, wraplength=self.page.winfo_width() or 1400)
        elif b.get("said"):
            you = b.get("you") or ""
            self.last_lbl.config(text=(f"{you}  →  " if you else "") + b["said"][:220], fg=DIM)
        else:
            self.last_lbl.config(text="")
        self.toast_lbl.config(text=self.toast[:160])
        for name, fn in (("batsy", self._batsy), ("room", self._room), ("recent", self._recent),
                         ("printer", self._printer), ("music", self._music), ("machines", self._machines),
                         ("today", self._today), ("company", self._company)):
            body = self.cards[name]
            for c in body.winfo_children():
                c.destroy()
            try:
                fn(body)
            except Exception:
                log.exception("space card %s", name)

    # pieces
    def _btn(self, parent, text: str, cmd, on=False, tint=None, small=False):
        bg = tint if (on and tint) else ("#ffffff" if on else CARD2)
        fg = "#000000" if (on and not tint) else FG
        l = tk.Label(parent, text=text, bg=bg, fg=fg, font=font(8 if small else 9, True), padx=10 if small else 8,
                     pady=3 if small else 7, cursor="hand2")
        l.bind("<Button-1>", lambda e: cmd())
        l.bind("<Enter>", lambda e: l.config(bg="#3a3a40") if not on else None)
        l.bind("<Leave>", lambda e: l.config(bg=bg))
        return l

    def _row(self, parent, text: str, detail: str = "", mark: str = "○", mark_fg=DIM):
        r = tk.Frame(parent, bg=CARD)
        r.pack(fill="x", pady=2)
        tk.Label(r, text=mark, bg=CARD, fg=mark_fg, font=font(9)).pack(side="left", anchor="n")
        if detail:
            tk.Label(r, text=detail, bg=CARD, fg=FAINT, font=font(8)).pack(side="right", anchor="n")
        tk.Label(r, text=text, bg=CARD, fg=FG, font=font(9), justify="left", anchor="w", wraplength=330).pack(
            side="left", fill="x", padx=(6, 0))

    def _empty(self, parent, text: str):
        tk.Label(parent, text=text, bg=CARD, fg=FAINT, font=font(9)).pack(anchor="w")

    def _ring(self, parent, value: float, text: str, label: str, color="#e5e5ea", size=44):
        f = tk.Frame(parent, bg=CARD)
        c = tk.Canvas(f, width=size, height=size, bg=CARD, highlightthickness=0)
        pad = 4
        c.create_oval(pad, pad, size - pad, size - pad, outline="#3a3a40", width=3)
        v = max(0.0, min(1.0, value))
        if v > 0:
            c.create_arc(pad, pad, size - pad, size - pad, start=90, extent=-359.9 * v, style="arc", outline=color, width=3)
        c.create_text(size / 2, size / 2, text=text, fill=FG, font=font(9, True))
        c.pack()
        tk.Label(f, text=label, bg=CARD, fg=DIM, font=font(8)).pack()
        return f

    # cards
    def _batsy(self, body):
        b = self.status.get("batsy") or {}
        muted, mic_off = bool(b.get("voice_muted")), bool(b.get("listening_paused"))
        items = [
            ("■", "Stop", False, lambda: self.run("/api/batsy", {"action": "stop"})),
            ("🔇" if muted else "🔊", "Muted" if muted else "Voice", not muted,
             lambda: self.run("/api/web/remote", {"action": "self", "what": "unmute" if muted else "mute"})),
            ("🎙", "Mic off" if mic_off else "Mic", not mic_off,
             lambda: self.run("/api/web/remote", {"action": "self", "what": "mic_on" if mic_off else "mic_off"})),
            ("🔉", "Quieter", False, lambda: self.run("/api/web/remote", {"action": "self", "what": "quieter"})),
            ("↓", "Update", False, lambda: self.run("/api/web/remote", {"action": "update"})),
            ("↻", "Restart", False, lambda: self.run("/api/web/remote", {"action": "restart"})),
            ("🌐", "Website", False, lambda: (__import__("webbrowser").open(client.url("/web/")), self.hide())),
            ("⚙", "Settings", False, lambda: (self.hide(), __import__("batsywin.settings", fromlist=["x"]).open_settings())),
        ]
        g = tk.Frame(body, bg=CARD)
        g.pack(fill="x")
        for i, (glyph, label, on, fn) in enumerate(items):
            g.columnconfigure(i % 4, weight=1)
            cell = tk.Frame(g, bg=CARD)
            cell.grid(row=i // 4, column=i % 4, pady=5)
            c = tk.Canvas(cell, width=40, height=40, bg=CARD, highlightthickness=0, cursor="hand2")
            c.create_oval(1, 1, 39, 39, fill="#ffffff" if on else CARD2, outline="")
            c.create_text(20, 20, text=glyph, fill="#000000" if on else FG, font=font(11))
            c.pack()
            c.bind("<Button-1>", lambda e, f=fn: f())
            tk.Label(cell, text=label, bg=CARD, fg=DIM, font=font(8)).pack(pady=(3, 0))

    def _room(self, body):
        r = tk.Frame(body, bg=CARD)
        r.pack(fill="x")
        self._btn(r, "💡  On", lambda: self.run("/api/home", {"action": "on"})).pack(side="left", fill="x", expand=True, padx=(0, 4))
        self._btn(r, "Off", lambda: self.run("/api/home", {"action": "off"})).pack(side="left", fill="x", expand=True, padx=(4, 0))

    def _recent(self, body):
        ev = self.status.get("events") or []
        if not ev:
            return self._empty(body, "All quiet")
        for e in ev[:3]:
            self._row(body, e.get("text") or e.get("title") or "", _ago(e.get("t") or time.time()), "•")

    def _printer(self, body):
        p = self.status.get("printer") or {}
        if not p or p.get("connected") is False:
            return self._empty(body, "No printer" if not p else "Not connected")
        printing, paused = bool(p.get("printing")), bool(p.get("paused"))
        pct = float(p.get("progress") or 0)
        job = (p.get("job") or "").split(" · ")[-1]
        top = tk.Frame(body, bg=CARD)
        top.pack(fill="x")
        if self.camera is not None:
            tk.Label(top, image=self.camera, bg="#000000").pack(side="left", padx=(0, 12))
        else:
            tk.Label(top, text="no camera", bg="#1a1a1d", fg=FAINT, font=font(8), width=14, height=5).pack(side="left", padx=(0, 12))
        info = tk.Frame(top, bg=CARD)
        info.pack(side="left", fill="x", expand=True, anchor="n")
        title = (job or "Printing") if printing else ("Finished" if p.get("done") else "Ready")
        tk.Label(info, text=title[:40], bg=CARD, fg=FG, font=font(10, True), anchor="w").pack(fill="x")
        if printing:
            tk.Label(info, text=f"{int(pct)} %" + (" · paused" if paused else ""), bg=CARD, fg=FG, font=font(16, True),
                     anchor="w").pack(fill="x")
            if p.get("remaining_s"):
                r = float(p["remaining_s"])
                tk.Label(info, text=f"{_dur(r)} left · done {_clock(time.time() + r)}", bg=CARD, fg=DIM, font=font(8),
                         anchor="w").pack(fill="x")
        else:
            tk.Label(info, text="Bed is free", bg=CARD, fg=DIM, font=font(8), anchor="w").pack(fill="x")
        if printing:
            bar = tk.Canvas(body, height=6, bg=CARD, highlightthickness=0)
            bar.pack(fill="x", pady=(10, 0))
            bar.update_idletasks()
            wd = bar.winfo_width() or 300
            bar.create_rectangle(0, 0, wd, 6, fill="#3a3a40", width=0)
            bar.create_rectangle(0, 0, max(6, wd * pct / 100), 6, fill="#8e8e93" if paused else TINT["printer"], width=0)
        temps = tk.Frame(body, bg=CARD)
        temps.pack(fill="x", pady=(10, 0))
        for label, now, target in (("nozzle", p.get("hotend"), p.get("hotend_target")), ("bed", p.get("bed"), p.get("bed_target"))):
            t = f"{int(now or 0)}°" + (f" / {int(target)}°" if target else "")
            tk.Label(temps, text=f"{t}  {label}", bg=CARD2, fg=FG, font=font(8, True), padx=8, pady=2).pack(side="left", padx=(0, 6))
        if p.get("error"):
            tk.Label(body, text="⚠ " + str(p["error"])[:80], bg=CARD, fg="#ff9f0a", font=font(8), anchor="w").pack(fill="x", pady=(6, 0))
        row = tk.Frame(body, bg=CARD)
        row.pack(fill="x", pady=(10, 0))
        if printing:
            self._btn(row, "▶  Resume" if paused else "❚❚  Pause",
                      lambda: self.run("/api/printer", {"action": "resume" if paused else "pause"})).pack(
                side="left", fill="x", expand=True, padx=(0, 4))
            if self.confirm_cancel:
                def really():
                    self.confirm_cancel = False
                    self.run("/api/printer", {"action": "cancel"})
                self._btn(row, "Really cancel?", really, on=True, tint="#ff453a").pack(side="left", fill="x", expand=True, padx=(4, 0))
            else:
                def ask_cancel():
                    self.confirm_cancel = True
                    self._render()
                self._btn(row, "✕  Cancel", ask_cancel).pack(side="left", fill="x", expand=True, padx=(4, 0))
        else:
            self._btn(row, "🔥  Preheat", lambda: self.run("/api/printer", {"action": "preheat"})).pack(
                side="left", fill="x", expand=True, padx=(0, 4))
            self._btn(row, "❄  Cool", lambda: self.run("/api/printer", {"action": "cool"})).pack(
                side="left", fill="x", expand=True, padx=(4, 0))

    def _music(self, body):
        sp = self.status.get("spotify") or {}
        tk.Label(body, text=sp.get("title") or "Not playing", bg=CARD, fg=FG, font=font(10, True), anchor="w").pack(fill="x")
        tk.Label(body, text=sp.get("artist") or "Spotify", bg=CARD, fg=DIM, font=font(9), anchor="w").pack(fill="x")
        row = tk.Frame(body, bg=CARD)
        row.pack(pady=(10, 0))
        for glyph, action, size in (("⏮", "previous", 14), ("⏸" if sp.get("playing") else "▶", "toggle", 18), ("⏭", "next", 14)):
            l = tk.Label(row, text=glyph, bg=CARD, fg=FG, font=font(size), padx=14, cursor="hand2")
            l.pack(side="left")
            l.bind("<Button-1>", lambda e, a=action: self.run("/api/spotify", {"action": a}))

    def _machines(self, body):
        ms = self.status.get("machines") or []
        if not ms:
            return self._empty(body, "No machines")
        for i, m in enumerate(ms):
            online = bool(m.get("online"))
            head = tk.Frame(body, bg=CARD)
            head.pack(fill="x", pady=(10 if i else 0, 6))
            tk.Label(head, text=m.get("name") or "", bg=CARD, fg=FG, font=font(10, True)).pack(side="left")
            if m.get("battery") is not None:
                tk.Label(head, text=f"{int(m['battery'])}%" + (" ⚡" if m.get("charging") else ""), bg=CARD, fg=DIM,
                         font=font(8)).pack(side="right")
            elif not online:
                tk.Label(head, text="Offline", bg=CARD, fg=FAINT, font=font(8)).pack(side="right")
            if online:
                rings = tk.Frame(body, bg=CARD)
                rings.pack(fill="x")
                temp = m.get("temp")
                for j, (label, v, txt, hot) in enumerate((
                        ("CPU", m.get("cpu") or 0, str(int(m.get("cpu") or 0)), False),
                        ("RAM", m.get("ram") or 0, str(int(m.get("ram") or 0)), False),
                        ("°C", temp or 0, str(int(temp)) if temp is not None else "–", (temp or 0) >= 90),
                        ("Disk", m.get("disk") or 0, str(int(m.get("disk") or 0)), False))):
                    rings.columnconfigure(j, weight=1)
                    self._ring(rings, float(v) / 100, txt, label, "#ff9f0a" if hot else "#e5e5ea").grid(row=0, column=j)
            if m.get("kind") == "pc":
                row = tk.Frame(body, bg=CARD)
                row.pack(fill="x", pady=(8, 0))
                if online:
                    self._btn(row, "🔒  Lock", lambda: self.run("/api/pc", {"action": "lock"})).pack(side="left", fill="x", expand=True, padx=(0, 4))
                    self._btn(row, "☾  Sleep", lambda: self.run("/api/pc", {"action": "sleep"})).pack(side="left", fill="x", expand=True, padx=(4, 0))
                else:
                    self._btn(row, "⏻  Wake", lambda: self.run("/api/pc", {"action": "wake"})).pack(fill="x")
            if i < len(ms) - 1:
                tk.Frame(body, bg=LINE, height=1).pack(fill="x", pady=(10, 0))

    def _today(self, body):
        b = self.status.get("batsy") or {}
        nxt, today, coming = b.get("next_reminder") or {}, b.get("today") or [], b.get("coming") or []
        if nxt.get("at"):
            self._row(body, nxt.get("what") or "", "", _clock(nxt["at"]), TINT["today"])
        for t in today[:4]:
            self._row(body, t.get("text") or "", "", "●" if t.get("done") else "○")
        for t in coming[:3]:
            self._row(body, t.get("text") or "", t.get("when") or "", "▫")
        if not (nxt or today or coming):
            self._empty(body, "Nothing due")

    def _company(self, body):
        sh = self.shop
        if not sh:
            return self._empty(body, "Loading the company…")
        tk.Label(body, text=sh.get("today") or "", bg=CARD, fg=DIM, font=font(9), anchor="w").pack(fill="x", pady=(0, 10))
        row = tk.Frame(body, bg=CARD)
        row.pack(fill="x")
        panes = [tk.Frame(row, bg=CARD) for _ in range(4)]
        widths = (240, 420, 380, 0)
        for i, pn in enumerate(panes):
            if widths[i]:
                pn.configure(width=widths[i])
                pn.grid(row=0, column=i * 2, sticky="nw")
                pn.grid_propagate(True)
                row.columnconfigure(i * 2, minsize=widths[i])
            else:
                pn.grid(row=0, column=i * 2, sticky="nwe")
                row.columnconfigure(i * 2, weight=1)
            if i < 3:
                tk.Frame(row, bg=LINE, width=1).grid(row=0, column=i * 2 + 1, sticky="ns", padx=12)

        def pane_title(p, text):
            tk.Label(p, text=text.upper(), bg=CARD, fg=FAINT, font=font(8, True)).pack(anchor="w", pady=(0, 6))

        # money
        m = sh.get("month") or {}
        p = panes[0]
        pane_title(p, "Last 30 days")
        tk.Label(p, text=_rupees(m.get("revenue")), bg=CARD, fg=FG, font=font(22, True)).pack(anchor="w")
        tk.Label(p, text=f"revenue · {int(m.get('orders_delivered') or 0)} delivered", bg=CARD, fg=DIM, font=font(8)).pack(anchor="w")
        fig = tk.Frame(p, bg=CARD)
        fig.pack(fill="x", pady=(8, 0))
        fail = float(m.get("failure_rate") or 0)
        for k, (val, label, warn) in enumerate(((_rupees(m.get("profit")), "profit", False),
                                                (_rupees(m.get("owed")), "owed", (m.get("owed") or 0) > 0),
                                                (f"{round(fail * 100)}%", "failed prints", fail > 0.25),
                                                (f"{round(m.get('print_hours') or 0)} h", "printing", False))):
            cell = tk.Frame(fig, bg=CARD2, padx=9, pady=5)
            cell.grid(row=k // 2, column=k % 2, sticky="ew", padx=(0, 6), pady=(0, 6))
            fig.columnconfigure(k % 2, weight=1)
            tk.Label(cell, text=val, bg=CARD2, fg="#ff9f0a" if warn else FG, font=font(10, True)).pack(anchor="w")
            tk.Label(cell, text=label, bg=CARD2, fg=DIM, font=font(8)).pack(anchor="w")

        # open orders
        p = panes[1]
        pane_title(p, f"Open orders · {len(self.orders)}")
        if not self.orders:
            self._empty(p, "No open orders")
        today = time.strftime("%Y-%m-%d")
        for o in self.orders[:4]:
            r = tk.Frame(p, bg=CARD)
            r.pack(fill="x", pady=3)
            tk.Label(r, text=(o.get("code") or "").replace("PD-", ""), bg=CARD, fg=DIM, font=font(8, True), width=9,
                     anchor="w").pack(side="left", anchor="n")
            right = tk.Frame(r, bg=CARD)
            right.pack(side="right", anchor="n")
            due = o.get("due") or ""
            tk.Label(right, text=_rupees(o.get("charge") or o.get("price")), bg=CARD, fg=FG, font=font(9, True)).pack(anchor="e")
            tk.Label(right, text="quote" if o.get("status") == "quote" else (f"due {due[5:]}" if due else o.get("status", "")),
                     bg=CARD, fg="#ff453a" if due and due < today else DIM, font=font(8)).pack(anchor="e")
            mid = tk.Frame(r, bg=CARD)
            mid.pack(side="left", fill="x", expand=True)
            tk.Label(mid, text=(o.get("customer") or {}).get("name") or "—", bg=CARD, fg=FG, font=font(9, True), anchor="w").pack(fill="x")
            tk.Label(mid, text=(o.get("title") or "").split("\n")[0][:60], bg=CARD, fg=DIM, font=font(8), anchor="w").pack(fill="x")

        # print queue
        p = panes[2]
        q = sh.get("queue") or []
        pane_title(p, f"Print queue · {len(q)}")
        if not q:
            self._empty(p, "Nothing queued")
        busy = bool((self.status.get("printer") or {}).get("printing"))
        for j in q[:4]:
            jid, st = int(j.get("id") or 0), j.get("status") or ""
            r = tk.Frame(p, bg=CARD)
            r.pack(fill="x", pady=3)
            tk.Label(r, text="●", bg=CARD, fg="#ff453a" if st == "failed" else (TINT["printer"] if st == "printing" else FAINT),
                     font=font(7)).pack(side="left", anchor="n", pady=(3, 0))
            if st == "failed":
                self._btn(r, "Reprint", lambda i=jid: self.run("/api/shop/queue", {"action": "reprint", "id": i}),
                          small=True).pack(side="right")
            elif st != "printing" and not busy:
                if self.confirm_print == jid:
                    def go(i=jid):
                        self.confirm_print = None
                        self.run("/api/shop/queue", {"action": "print", "id": i})
                    self._btn(r, "Bed clear? Print", go, on=True, tint=TINT["printer"], small=True).pack(side="right")
                else:
                    def ask(i=jid):
                        self.confirm_print = i
                        self._render()
                    self._btn(r, "Print", ask, small=True).pack(side="right")
            mid = tk.Frame(r, bg=CARD)
            mid.pack(side="left", fill="x", expand=True, padx=(6, 0))
            tk.Label(mid, text=j.get("part") or "", bg=CARD, fg=FG, font=font(9, True), anchor="w").pack(fill="x")
            tk.Label(mid, text=f"{j.get('customer') or ''} · {float(j.get('left_hours') or 0):.1f} h · {st}", bg=CARD,
                     fg=DIM, font=font(8), anchor="w").pack(fill="x")

        # activity
        p = panes[3]
        pane_title(p, "Activity")
        ev = sh.get("events") or []
        if not ev:
            self._empty(p, "Nothing yet")
        for e in ev[:5]:
            r = tk.Frame(p, bg=CARD)
            r.pack(fill="x", pady=2)
            tk.Label(r, text=_ago(e.get("t") or time.time()), bg=CARD, fg=FAINT, font=font(8)).pack(side="right", anchor="n")
            tk.Label(r, text=e.get("text") or "", bg=CARD, fg=FG, font=font(8), anchor="w", justify="left",
                     wraplength=420).pack(side="left", fill="x")
