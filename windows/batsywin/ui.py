"""Everything you see: the answer card (HUD), the command bar, the area picker and Settings. Tk, on the main thread;
other threads hand work to it with ui.call(fn, ...)."""
from __future__ import annotations

import logging
import os
import queue
import re
import threading
import time
import tkinter as tk
from dataclasses import dataclass, field
from tkinter import filedialog, ttk

from PIL import Image, ImageEnhance, ImageGrab, ImageTk

from batsywin import capture, client, config, winapi

log = logging.getLogger("batsy.ui")

# Windows 11 dark (Fluent): neutral greys, one accent, nothing else
BG, CARD, FG, DIM, ACCENT, LINE = "#202020", "#2c2c2c", "#ffffff", "#a0a0a0", "#60cdff", "#3d3d3d"
RED = "#ff5a5a"
FONT = "Segoe UI" if winapi.IS_WIN else "Helvetica"

ICON_FONT: str | None = None  # set in init() when Windows' icon font is installed

root: tk.Tk | None = None
_q: queue.Queue = queue.Queue()


def init() -> tk.Tk:
    global root
    root = tk.Tk()
    root.withdraw()
    root.title("Batsy")
    global ICON_FONT
    try:
        from tkinter import font as tkfont

        have = set(tkfont.families(root))
        ICON_FONT = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in have), None)
    except Exception:
        ICON_FONT = None
    _pump()
    return root


def call(fn, *a, **k) -> None:
    """Run fn on the UI thread (safe from any thread)."""
    _q.put((fn, a, k))


def _pump() -> None:
    try:
        while True:
            fn, a, k = _q.get_nowait()
            try:
                fn(*a, **k)
            except Exception:
                log.exception("ui call %s", getattr(fn, "__name__", fn))
    except queue.Empty:
        pass
    root.after(25, _pump)


def background(fn, *a) -> None:
    threading.Thread(target=fn, args=a, daemon=True).start()


def plain(s: str) -> str:
    """Markdown, as plain text for a label."""
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"^#+\s*", "", s, flags=re.M)
    return s


# --- the answer card ------------------------------------------------------------------------------------------------
class HUD:
    """A small card on top of everything (where Settings says): listening, thinking, the answer, a one-liner, a
    suggestion to click, or a yes / no question. Never takes the keyboard from what you're doing.
    Listening and thinking are a small pill; the answer is a plain card. Rounded by Windows 11 itself."""

    def __init__(self):
        w = self.w = tk.Toplevel(root)
        w.withdraw()
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        try:
            w.attributes("-alpha", 0.96)
        except tk.TclError:
            pass
        w.configure(bg=CARD)
        f = self.f = tk.Frame(w, bg=CARD, padx=16, pady=11)
        f.pack(fill="both", expand=True)
        top = self.top = tk.Frame(f, bg=CARD)
        top.pack(fill="x")
        self.mark = tk.Canvas(top, width=14, height=14, bg=CARD, highlightthickness=0)  # red dot / spinner
        body = self.body = tk.Frame(top, bg=CARD)
        body.pack(side="left", fill="both", expand=True)
        self.heard = tk.Label(body, text="", bg=CARD, fg=DIM, font=(FONT, 9), justify="left", anchor="w")
        self.text = tk.Label(body, text="", bg=CARD, fg=FG, font=(FONT, 10), justify="left", anchor="w")
        self.text.pack(fill="x", anchor="w")
        self.bars = tk.Canvas(top, width=26, height=14, bg=CARD, highlightthickness=0)  # follows your voice
        self.buttons = tk.Frame(f, bg=CARD)
        self.on_tap = None
        self.hide_job = None
        self.spin_job = None
        self.styled = False
        self.width = 380
        for x in (f, top, body, self.text, self.heard, self.mark, self.bars):
            x.bind("<Button-1>", self._tap)

    def _tap(self, _e=None):
        act = self.on_tap
        if self.buttons.winfo_ismapped():
            return
        self.hide()
        if act:
            act()

    def _layout(self, mode: str, heard: str, text: str, width: int, buttons=()):
        self.on_tap = None
        self.mode = mode
        if self.spin_job:
            root.after_cancel(self.spin_job)
            self.spin_job = None
        pill = mode in ("listening", "thinking")
        self.f.config(pady=10 if pill else 12)
        self.mark.pack_forget()
        self.bars.pack_forget()
        self.mark.delete("all")
        if pill:
            self.mark.pack(side="left", padx=(0, 10), before=self.body)
            if mode == "listening":
                self.mark.create_oval(3, 3, 11, 11, fill=RED, width=0)
                self.bars.pack(side="right", padx=(10, 0))
            else:
                self._spin(0)
        if heard:
            self.heard.config(text=heard[:160], wraplength=width - 40)
            self.heard.pack(fill="x", anchor="w", before=self.text)
        else:
            self.heard.pack_forget()
        self.text.config(text=plain(text), wraplength=width - (90 if pill else 36),
                         fg=DIM if pill else FG, font=(FONT, 10))
        for c in self.buttons.winfo_children():
            c.destroy()
        if buttons:
            for label, fn in buttons:
                primary = label in ("Yes", "Explain")
                tk.Button(self.buttons, text=label, command=fn, bg=ACCENT if primary else LINE,
                          fg="#000000" if primary else FG, relief="flat", bd=0, padx=16, pady=4, font=(FONT, 9),
                          activebackground=ACCENT if primary else "#4a4a4a", activeforeground="#000000" if primary else FG,
                          cursor="hand2").pack(side="right", padx=(6, 0))
            self.buttons.pack(fill="x", pady=(10, 0))
        else:
            self.buttons.pack_forget()
        self.width = width

    def _spin(self, a: int):
        """A thin progress ring, like Windows' own."""
        c = self.mark
        c.delete("all")
        c.create_arc(2, 2, 12, 12, start=a, extent=100, style="arc", outline=FG, width=1.6)
        self.spin_job = root.after(30, self._spin, (a - 12) % 360)

    def _present(self, auto_hide: float | None):
        w = self.w
        if self.hide_job:
            root.after_cancel(self.hide_job)
            self.hide_job = None
        w.update_idletasks()
        width = self.width
        height = self.f.winfo_reqheight()
        l, t, r, b = winapi.monitor_at_mouse(work=True)
        place = config.get("hud_place") or "top"
        x = r - width - 18 if place.endswith("Right") else (l + r) // 2 - width // 2
        y = b - height - 18 if place.startswith("bottom") else t + 14
        w.geometry(f"{width}x{height}+{x}+{y}")
        w.deiconify()
        w.lift()
        if not self.styled:
            self.styled = True
            winapi.no_activate(w)
            winapi.round_corners(w, border=0x003D3D3D)
        if auto_hide:
            self.hide_job = root.after(int(auto_hide * 1000), self.hide)

    def listening(self):
        self._layout("listening", "", "Listening…", 260)
        self.level(0)
        self._present(None)

    def level(self, v: float):
        c = self.bars
        c.delete("all")
        v = max(0.0, min(1.0, v))
        for i, k in enumerate((0.45, 0.75, 1.0, 0.7, 0.5)):
            h = max(3, 14 * k * (0.2 + 0.8 * v))
            x = i * 5.5 + 1
            c.create_line(x, 7 - h / 2, x, 7 + h / 2, fill="#d0d0d0", width=2.5, capstyle="round")

    def thinking(self, heard: str = ""):
        self._layout("thinking", heard, "Thinking…", 300 if not heard else 420)
        self._present(120)

    def answer(self, heard: str, say: str):
        say = say or "Done."
        self._layout("answer", heard, say, 480)
        self._present(min(float(config.get("hud_seconds") or 30), 5 + len(say) / 18))

    def flash(self, text: str, icon: str = ""):
        self._layout("flash", "", text, 360)
        self._present(2.8)

    def offer(self, text: str, action, icon: str = ""):
        """A suggestion: click it to do it (it goes away by itself otherwise)."""
        self._layout("flash", "", text, 400)
        self.on_tap = action
        self._present(7)

    def confirm(self, question: str, on_answer):
        """Batsy asks yes or no (before something risky). Stays up two minutes."""
        def pick(yes):
            self.hide()
            on_answer(yes)

        self._layout("confirm", "Batsy asks", question, 440, buttons=[("No", lambda: pick(False)), ("Yes", lambda: pick(True))])
        self._present(120)

    def hide(self):
        if self.hide_job:
            root.after_cancel(self.hide_job)
            self.hide_job = None
        if self.spin_job:
            root.after_cancel(self.spin_job)
            self.spin_job = None
        self.on_tap = None
        self.w.withdraw()


# --- attachments and the command bar ----------------------------------------------------------------------------------
@dataclass
class Attachment:
    kind: str                       # screen | window | region | clipboard | photo | file | text
    image: Image.Image | None = None
    file: str = ""
    text: str = ""

    @property
    def label(self) -> str:
        return {"screen": "Your screen", "window": "This window", "region": "An area of the screen",
                "clipboard": "The copied picture", "photo": os.path.basename(self.file) or "A picture",
                "file": os.path.basename(self.file), "text": f"Text ({len(self.text)} characters)"}.get(self.kind, "")

    @property
    def icon(self) -> str:
        return {"screen": "🖥", "window": "🪟", "region": "⬚", "clipboard": "📋", "photo": "🖼", "file": "📄",
                "text": "📝"}.get(self.kind, "📎")


IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff"}


def attachment_for_file(path: str) -> Attachment:
    if os.path.splitext(path)[1].lower() in IMAGE_EXT:
        try:
            return Attachment("photo", image=Image.open(path).convert("RGB"), file=path)
        except Exception:
            pass
    return Attachment("file", file=path)


@dataclass
class Confirm:
    cid: object
    question: str
    t: float = field(default_factory=time.time)


class Bar:
    """⌃⌥Space: type to Batsy. Attach the screen, a window, an area, the clipboard, a file or a picture."""

    def __init__(self, hud: HUD):
        self.hud = hud
        self.attachment: Attachment | None = None
        self.confirm: Confirm | None = None
        self.busy = False
        w = self.w = tk.Toplevel(root)
        w.withdraw()
        w.title("Batsy")
        w.configure(bg=BG)
        w.attributes("-topmost", True)
        w.resizable(True, True)
        w.protocol("WM_DELETE_WINDOW", self.hide)
        try:
            w.attributes("-toolwindow", True)
        except tk.TclError:
            pass

        self.log = tk.Text(w, bg=BG, fg=FG, font=(FONT, 10), wrap="word", height=12, relief="flat", padx=14, pady=10,
                           insertbackground=FG, highlightthickness=0, state="disabled", cursor="arrow")
        self.log.tag_config("you", foreground=DIM, spacing1=8)
        self.log.tag_config("batsy", foreground=FG, spacing1=2, spacing3=4)
        self.log.tag_config("warn", foreground="#ff9b8b", spacing1=2)
        self.log.tag_config("hint", foreground=DIM, font=(FONT, 9))
        self.log.pack(fill="both", expand=True)

        self.chip = tk.Frame(w, bg=BG)
        self.chip_label = tk.Label(self.chip, text="", bg=LINE, fg=FG, font=(FONT, 9), padx=8, pady=2)
        self.chip_label.pack(side="left", padx=(14, 4), pady=(4, 0))
        tk.Button(self.chip, text="✕", command=self.clear_attachment, bg=BG, fg=DIM, relief="flat", bd=0,
                  font=(FONT, 9), cursor="hand2", activebackground=BG).pack(side="left", pady=(4, 0))

        row = tk.Frame(w, bg=CARD)
        row.pack(fill="x", side="bottom")
        self.entry = tk.Entry(row, bg=CARD, fg=FG, insertbackground=FG, relief="flat", font=(FONT, 13),
                              highlightthickness=0)
        self.entry.pack(side="left", fill="x", expand=True, padx=(14, 6), pady=12)
        # Windows' own icon font (Segoe Fluent Icons on 11, MDL2 Assets on 10); plain words elsewhere
        icons = ICON_FONT is not None
        for label, tip, fn in (("\ue723" if icons else "File", "Attach a file", self.choose_file),
                               ("\ue7a8" if icons else "Area", "An area", lambda: self.attach("area")),
                               ("\ue8a7" if icons else "Window", "This window", lambda: self.attach("window")),
                               ("\ue7f4" if icons else "Screen", "The screen", lambda: self.attach("screen"))):
            b = tk.Button(row, text=label, command=fn, bg=CARD, fg=DIM, relief="flat", bd=0,
                          font=(ICON_FONT, 12) if icons else (FONT, 9), padx=6,
                          cursor="hand2", activebackground=LINE, activeforeground=FG)
            b.pack(side="right", padx=3)
            _tip(b, tip)
        self.hint = tk.Label(w, text="", bg=BG, fg=DIM, font=(FONT, 8), anchor="w")
        self.hint.pack(fill="x", side="bottom", padx=14)

        self.entry.bind("<Return>", lambda e: self.send())
        self.entry.bind("<Escape>", lambda e: self.hide())
        self.entry.bind("<Control-v>", self._paste)
        self.entry.bind("<Control-V>", self._paste)
        w.bind("<Escape>", lambda e: self.hide())
        self._say("Ask anything. /note … keeps it in your brain. Ctrl+V pastes a picture too.", "hint")

    # showing
    @property
    def visible(self) -> bool:
        return bool(self.w.winfo_ismapped())

    def toggle(self):
        self.hide() if self.visible else self.show()

    def show(self, attach: Attachment | None = None, prefill: str = ""):
        if attach is not None:
            self.attachment = attach
        if prefill:
            self.entry.delete(0, "end")
            self.entry.insert(0, prefill)
        self._refresh()
        if not self.visible:
            l, t, r, b = winapi.monitor_at_mouse(work=True)
            wd, ht = 680, 420
            self.w.geometry(f"{wd}x{ht}+{(l + r) // 2 - wd // 2}+{t + (b - t) // 5}")
            self.w.deiconify()
            winapi.round_corners(self.w, border=0x003D3D3D)  # dark frame, rounded (Windows 11)
        self.w.lift()
        winapi.bring_to_front(self.w)
        self.w.after(60, lambda: (self.w.focus_force(), self.entry.focus_set()))

    def hide(self):
        self.w.withdraw()

    def _refresh(self):
        a = self.attachment
        if a:
            self.chip_label.config(text=f"{a.icon}  {a.label}")
            self.chip.pack(fill="x", side="bottom", before=self.hint)
            self.hint.config(text="Ask a question, or Enter to send it to the laptop" if a.kind == "file"
                             else "Goes with your question (Enter alone: “what is this?”)")
        else:
            self.chip.pack_forget()
            self.hint.config(text="Enter to send · Esc to close · /note to remember")
        if self.confirm and time.time() - self.confirm.t < 300:
            self.hint.config(text="Batsy asked a yes / no question: type yes or no")

    def clear_attachment(self):
        self.attachment = None
        self._refresh()

    def _say(self, text: str, tag: str):
        self.log.config(state="normal")
        self.log.insert("end", ("You: " if tag == "you" else "") + plain(text).strip() + "\n", tag)
        self.log.config(state="disabled")
        self.log.see("end")

    def record(self, you: str, batsy: str):
        """A voice exchange (push to talk), kept in the bar's history."""
        if you:
            self._say(you, "you")
        if batsy:
            self._say(batsy, "batsy")

    def ask_confirm(self, cid, question: str):
        self.confirm = Confirm(cid, question)
        self._say(f"Batsy asks: {question} (yes / no)", "batsy")
        self._refresh()

    # attaching
    def attach(self, kind: str):
        """Take the picture with the bar out of the way, then show it attached."""
        was = self.visible
        self.hide()

        def take():
            if kind == "area":
                pick_region(lambda img: self.show(Attachment("region", image=img)) if img else (was and self.show()))
                return
            try:
                img = capture.screen() if kind == "screen" else capture.window()
                self.show(Attachment(kind, image=img))
            except Exception as e:
                self.hud.flash(f"Couldn't take the picture: {e}", "⚠")

        root.after(180 if was else 0, take)

    def attach_clipboard(self):
        try:
            got = ImageGrab.grabclipboard()
        except Exception:
            got = None
        if isinstance(got, Image.Image):
            return self.show(Attachment("clipboard", image=got.convert("RGB")))
        if isinstance(got, list) and got:
            return self.show(attachment_for_file(got[0]))
        try:
            s = root.clipboard_get()
        except tk.TclError:
            s = ""
        if s.strip():
            return self.show(Attachment("text", text=s))
        self.hud.flash("The clipboard is empty.", "📋")

    def _paste(self, _e):
        try:
            got = ImageGrab.grabclipboard()
        except Exception:
            got = None
        if isinstance(got, Image.Image):
            self.attachment = Attachment("clipboard", image=got.convert("RGB"))
            self._refresh()
            return "break"
        if isinstance(got, list) and got:
            self.attachment = attachment_for_file(got[0])
            self._refresh()
            return "break"
        return None

    def choose_file(self):
        p = filedialog.askopenfilename(parent=self.w, title="Send a file to Batsy")
        if p:
            self.show(attachment_for_file(p))

    # sending
    def send(self):
        text = self.entry.get().strip()
        att = self.attachment
        if self.busy or (not text and att is None):
            return
        low = text.lower()
        if self.confirm and low in ("yes", "y", "yeah", "yep", "no", "n", "nope"):
            c = self.confirm
            self.confirm = None
            self.entry.delete(0, "end")
            self._say(text, "you")
            background(lambda: call(self._say, client.answer(c.cid, low.startswith("y")), "batsy"))
            self._refresh()
            return
        self.entry.delete(0, "end")
        self.attachment = None
        self._refresh()
        shown = text or (f"({att.label})" if att else "")
        if att and text:
            shown += f"  · {att.label}"
        self._say(shown, "you")
        self.busy = True
        self.hint.config(text="Batsy is thinking…")
        background(self._send, text, att)

    def _send(self, text: str, att: Attachment | None):
        low = text.lower()
        try:
            if low.startswith(("/note ", "/remember ")) or low == "/note":
                body = text.split(" ", 1)[1] if " " in text else ""
                if att and att.kind == "text":
                    body += "\n\n" + att.text
                say = client.note(body)
            elif att and att.kind == "text":
                say = client.ask(f"{text or 'Explain this.'}\n\n---\n{att.text[:20000]}")
            elif att and att.kind == "file":
                if not text:  # just sending it: it arrives like a Taildrop file
                    say = client.upload(att.file, "inbox").get("say") or "Sent."
                else:
                    r = client.upload(att.file, "ask")
                    say = client.ask(text, kind="file", path=r.get("path"))
            elif att and att.image is not None:
                say = client.ask(text, image=capture.jpeg(att.image), kind=att.kind)
            else:
                say = client.ask(text)
            ok = True
        except Exception as e:
            say, ok = str(e), False
        call(self._done, text, say, ok)

    def _done(self, text: str, say: str, ok: bool):
        self.busy = False
        self._refresh()
        self._say(say if ok else "⚠ " + say, "batsy" if ok else "warn")
        if ok:
            from batsywin import speech

            if config.get("speak_here"):
                speech.say(say)
        if not self.visible:
            self.hud.answer(text, say)


def _tip(widget, text: str):
    tip = {}

    def enter(_e):
        t = tip["w"] = tk.Toplevel(widget)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        tk.Label(t, text=text, bg=LINE, fg=FG, font=(FONT, 8), padx=6, pady=2).pack()
        t.geometry(f"+{widget.winfo_rootx()}+{widget.winfo_rooty() - 24}")

    def leave(_e):
        if tip.get("w"):
            tip.pop("w").destroy()

    widget.bind("<Enter>", enter)
    widget.bind("<Leave>", leave)


# --- picking an area of the screen -------------------------------------------------------------------------------------
def pick_region(done) -> None:
    """Drag over any part of any screen. done(image) or done(None) (Esc, or a click without a drag)."""
    full = capture.all_screens()
    vx, vy, vw, vh = winapi.virtual_screen() if winapi.IS_WIN else (0, 0, *full.size)
    top = tk.Toplevel(root)
    top.overrideredirect(True)
    top.attributes("-topmost", True)
    top.geometry(f"{vw}x{vh}+{vx}+{vy}")
    dim = ImageTk.PhotoImage(ImageEnhance.Brightness(full).enhance(0.55))
    c = tk.Canvas(top, width=vw, height=vh, highlightthickness=0, cursor="crosshair", bg="black")
    c.pack()
    c.create_image(0, 0, image=dim, anchor="nw")
    c.image = dim
    c.create_text(vw // 2 if not winapi.IS_WIN else (winapi.monitor_at_mouse()[0] + winapi.monitor_at_mouse()[2]) // 2 - vx,
                  40, text="Drag over what you want · Esc cancels", fill="white", font=(FONT, 14))
    st = {"x": 0, "y": 0, "r": None, "done": False}

    def finish(img):
        if st["done"]:
            return
        st["done"] = True
        top.destroy()
        done(img)

    def press(e):
        st["x"], st["y"] = e.x, e.y
        st["r"] = c.create_rectangle(e.x, e.y, e.x, e.y, outline="white", width=2)

    def drag(e):
        if st["r"]:
            c.coords(st["r"], st["x"], st["y"], e.x, e.y)

    def release(e):
        x0, x1 = sorted((st["x"], e.x))
        y0, y1 = sorted((st["y"], e.y))
        if x1 - x0 < 8 or y1 - y0 < 8:
            return finish(None)
        finish(full.crop((x0, y0, x1, y1)))

    c.bind("<ButtonPress-1>", press)
    c.bind("<B1-Motion>", drag)
    c.bind("<ButtonRelease-1>", release)
    top.bind("<Escape>", lambda e: finish(None))
    top.bind("<Button-3>", lambda e: finish(None))
    winapi.bring_to_front(top)
    top.after(50, top.focus_force)
