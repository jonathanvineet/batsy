"""Batsy for Windows: the bat in the tray. Start: pythonw Batsy.pyw (or Batsy.exe). See ../README.md."""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
import webbrowser

from batsywin import VERSION, client, config, hotkeys, speech, ui, winapi

log = logging.getLogger("batsy")
APP = None


def bat_icon(size: int = 64, color=(255, 255, 255, 255)):
    """Batsy's mark (the same bat as the Mac's menu bar icon)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    w, h, top = size, size * 0.56, size * 0.22

    def quad(p0, c, p1, n=12):
        return [((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * c[0] + t ** 2 * p1[0],
                 (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * c[1] + t ** 2 * p1[1]) for t in (i / n for i in range(1, n + 1))]

    def pt(x, y):
        return (x * w, top + y * h)

    pts = [pt(0.5, 0.28), pt(0.455, 0.12), pt(0.43, 0.3)]
    for c, p in (((0.2, 0.05), (0.0, 0.18)), ((0.12, 0.35), (0.12, 0.62)), ((0.22, 0.55), (0.3, 0.68)),
                 ((0.42, 0.7), (0.5, 1.0)), ((0.58, 0.7), (0.7, 0.68)), ((0.78, 0.55), (0.88, 0.62)),
                 ((0.88, 0.35), (1.0, 0.18)), ((0.8, 0.05), (0.57, 0.3))):
        pts += quad(pts[-1], pt(*c), pt(*p))
    pts.append(pt(0.545, 0.12))
    d.polygon(pts, fill=color)
    return img


class App:
    def __init__(self):
        from batsywin.ambient import HUD_REF, Ambient, ClipboardWatch
        from batsywin.commands import Loop
        from batsywin.talk import Talk

        ui.init()
        self.hud = ui.HUD()
        HUD_REF[0] = self.hud
        self.bar = ui.Bar(self.hud)
        self.talk = Talk(self.hud, self.bar)
        self.ambient = Ambient()
        self.clip = ClipboardWatch(self.hud, self.bar, self.ambient)
        self.loop = Loop(self.hud, self.bar, self.notify)
        self.icon = None
        from batsywin.space import Space

        self.space = Space()
        actions = {
            "bar": self.bar.toggle,
            "space": self.space.toggle,
            "screen": lambda: self.bar.attach("screen"),
            "window": lambda: self.bar.attach("window"),
            "area": lambda: self.bar.attach("area"),
            "clipboard": self.bar.attach_clipboard,
            "text": self.region_to_text,
            "stop": self.stop_talking,
        }
        hotkeys.ACTIONS.update({k: (lambda f=f: ui.call(f)) for k, f in actions.items()})
        self.actions = actions

    # --- actions
    def region_to_text(self):
        """Drag over anything: its text goes on the clipboard (read here, nothing sent)."""
        from batsywin import capture

        def got(img):
            if img is None:
                return

            def read():
                text = capture.ocr(img)
                ui.call(done, text)

            threading.Thread(target=read, daemon=True).start()

        def done(text):
            if not text:
                return self.hud.flash("No text there." if capture.ocr_available()
                                      else "Reading text needs Windows OCR (pip install -r requirements.txt).", "🔤")
            ui.root.clipboard_clear()
            ui.root.clipboard_append(text)
            n = len(text.splitlines())
            self.hud.flash(f"Copied {n} line{'s' if n != 1 else ''}: {text[:50]}", "🔤")

        ui.pick_region(got)

    def stop_talking(self):
        speech.stop()
        threading.Thread(target=client.stop, daemon=True).start()

    def notify(self, title: str, body: str):
        if self.icon is not None:
            try:
                self.icon.notify(body[:250], title[:60])
            except Exception as e:
                log.debug("notify: %s", e)

    def pause(self, secs: float):
        config.set("paused_until", time.time() + secs if secs else 0.0)

    # --- the tray
    def menu(self):
        import pystray
        from pystray import Menu, MenuItem as I

        from batsywin.ambient import Watcher
        from batsywin.commands import State

        def on(fn):
            return lambda icon, item: ui.call(fn)

        def keys(sid):
            k = config.shortcut(sid)
            return f"\t{hotkeys.pretty(k)}" if k else ""

        def items():
            head = (f"Batsy: {State.status or State.batsy or 'connected'}" if State.connected
                    else "Not connected to the laptop")
            yield I(head, lambda: None, enabled=False)
            if not State.connected and State.error:
                yield I("  " + State.error[:70], lambda: None, enabled=False)
            if client.friend():  # a friend's PC: their own chat and brain, nothing of the owner's
                yield Menu.SEPARATOR
                yield I("Ask Batsy…" + keys("bar"), on(self.bar.show), default=True)
                yield I("Ask about my screen" + keys("screen"), on(self.actions["screen"]))
                yield I("Ask about this window" + keys("window"), on(self.actions["window"]))
                yield I("Ask about an area…" + keys("area"), on(self.actions["area"]))
                yield I("Send clipboard to Batsy" + keys("clipboard"), on(self.actions["clipboard"]))
                yield I("Copy text from an area" + keys("text"), on(self.region_to_text))
                yield Menu.SEPARATOR
                yield I("My brain…", on(self.brain))
                yield I("Offer to explain errors I copy",
                        lambda: config.set("smart_clipboard", not config.get("smart_clipboard")),
                        checked=lambda item: bool(config.get("smart_clipboard")))
                yield Menu.SEPARATOR
                yield I("Open Batsy's website", lambda: webbrowser.open(client.url("/web/")))
                yield I("Settings…", on(self.settings))
                yield I("Quit Batsy", self.quit)
                return
            if State.playing:
                yield I("♪ " + State.playing[:60], Menu(
                    I("Play / pause", lambda: threading.Thread(target=client.spotify, args=("toggle",)).start()),
                    I("Next", lambda: threading.Thread(target=client.spotify, args=("next",)).start()),
                    I("Previous", lambda: threading.Thread(target=client.spotify, args=("previous",)).start())))
            yield Menu.SEPARATOR
            yield I("Batsy Space" + keys("space"), on(self.space.show))
            yield I("Ask Batsy…" + keys("bar"), on(self.bar.show), default=True)
            yield I("Ask about my screen" + keys("screen"), on(self.actions["screen"]))
            yield I("Ask about this window" + keys("window"), on(self.actions["window"]))
            yield I("Ask about an area…" + keys("area"), on(self.actions["area"]))
            yield I("Send clipboard to Batsy" + keys("clipboard"), on(self.actions["clipboard"]))
            yield I("Send a file to the laptop…", on(self.bar.choose_file))
            yield I("Copy text from an area" + keys("text"), on(self.region_to_text))
            yield I("Stop Batsy talking" + keys("stop"), on(self.stop_talking))
            yield Menu.SEPARATOR
            yield I("Batsy can see what I'm working on", lambda: config.set("ambient", not config.get("ambient")),
                    checked=lambda item: bool(config.get("ambient")))
            if config.get("ambient"):
                if time.time() < float(config.get("paused_until") or 0):
                    until = time.strftime("%H:%M", time.localtime(float(config.get("paused_until"))))
                    yield I(f"  Paused until {until}, resume", lambda: self.pause(0))
                else:
                    yield I("  Pause for 30 minutes", lambda: self.pause(1800))
                    yield I("  Pause for 2 hours", lambda: self.pause(7200))
                cur = self.ambient.current
                if cur.get("app"):
                    yield I(f"  Sees: {cur['app']}" + (f" — {cur['title'][:40]}" if cur.get("title") else ""), lambda: None,
                            enabled=False)
            if Watcher.shared.count:
                yield I(f"Stop watching the screen ({Watcher.shared.count})", lambda: Watcher.shared.clear())
            yield I("Offer to explain errors I copy",
                    lambda: config.set("smart_clipboard", not config.get("smart_clipboard")),
                    checked=lambda item: bool(config.get("smart_clipboard")))
            tk_ = config.get("talk_key")
            yield I((("Press " if config.get("talk_toggle") else "Hold ") + tk_.title() + " to talk") if tk_
                    else "Push to talk is off", lambda: None, enabled=False)
            yield Menu.SEPARATOR
            yield I("Open Batsy's website", lambda: webbrowser.open(client.url("/web/")))
            yield I("Settings…", on(self.settings))
            yield I("Quit Batsy", self.quit)

        return pystray.Menu(items)

    def brain(self):
        from batsywin.settings import open_brain

        open_brain()

    def settings(self):
        from batsywin.settings import open_settings

        open_settings()

    def quit(self, icon=None, item=None):
        speech.stop()
        if self.icon:
            self.icon.stop()
        ui.call(ui.root.destroy)

    def run(self):
        import pystray

        self.icon = pystray.Icon("Batsy", bat_icon(), f"Batsy {VERSION}", self.menu())
        threading.Thread(target=self.icon.run, daemon=True, name="tray").start()
        hotkeys.reload()
        self.ambient.start()
        self.clip.start()
        self.loop.start()
        if not os.path.exists(config.FILE):  # first run: start at login, and show Settings
            config.set("start_at_login", True)
            winapi.start_at_login(True)
            ui.root.after(800, self.settings)
            ui.root.after(1500, lambda: self.hud.flash(
                f"Batsy is in the tray. {hotkeys.pretty(config.shortcut('bar'))} to ask, hold "
                f"{(config.get('talk_key') or 'the talk key').title()} to talk.", "🦇"))
        ui.root.mainloop()


def send_files(paths: list[str]) -> None:
    """Explorer → Send to → Batsy: the files go to the laptop's inbox (like Taildrop). Runs on its own and exits."""
    import tkinter.messagebox as mb

    ok, bad = [], []
    for p in paths:
        try:
            if os.path.isfile(p):
                client.upload(p, "inbox")
                ok.append(os.path.basename(p))
        except Exception as e:
            bad.append(f"{os.path.basename(p)}: {e}")
    if bad:
        import tkinter as tk

        r = tk.Tk()
        r.withdraw()
        mb.showerror("Batsy", "Couldn't send:\n" + "\n".join(bad))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(config.DIR / "batsy.log", encoding="utf-8")]
                        if _logdir() else None)
    winapi.dpi_aware()
    config.load()
    args = sys.argv[1:]
    if args and args[0] == "--send":
        return send_files(args[1:])
    if not winapi.single_instance():
        return  # already running (in the tray)
    global APP
    APP = App()
    APP.run()


def _logdir() -> bool:
    try:
        config.DIR.mkdir(parents=True, exist_ok=True)
        return True
    except OSError:
        return False
