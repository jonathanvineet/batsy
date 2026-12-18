"""Batsy knows what you're working on: every few seconds the app in front, its window title, the page in the browser,
and (when the window changed, or every 20 s) the text on it, read here by Windows' OCR. Only text leaves the PC for
this, never a picture. Skipped when the screen is locked, when paused, and for the apps in Settings' private list.

Also: Watcher (Batsy asked to be told when some text shows up on the screen) and ClipboardWatch (copy an error,
Batsy offers to explain it)."""
from __future__ import annotations

import logging
import os
import re
import threading
import time

from batsywin import capture, client, config, ui, winapi

log = logging.getLogger("batsy.ambient")


class Ambient:
    def __init__(self):
        self.current = {"app": "", "title": "", "url": ""}
        self.last_key = ""
        self.last_text = ""
        self.last_sent = 0.0
        self.last_ocr = 0.0
        self.url_cache = ("", "")
        self.me = os.getpid()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="ambient").start()

    def _loop(self):
        while True:
            try:
                self.sense()
            except Exception as e:
                log.debug("ambient: %s", e)
            try:
                Watcher.shared.check()
            except Exception as e:
                log.debug("watch: %s", e)
            time.sleep(5)

    def sense(self):
        if client.friend():  # what's on screen is only told to the owner's Batsy
            self.current = {"app": "", "title": "", "url": ""}
            return
        idle, locked = winapi.idle_seconds(), winapi.locked()
        hwnd = winapi.foreground()
        if hwnd and winapi.pid_of(hwnd) == self.me:
            return  # the command bar is up: keep what was behind it
        exe_path = winapi.process_path(hwnd)
        exe = os.path.basename(exe_path).lower()
        name = winapi.app_name(exe_path) if exe_path else ""
        body = {"app": name, "idle": idle, "locked": locked}
        excluded = exe in [x.lower() for x in config.get("excluded") or []]
        if locked or config.ambient_paused() or excluded or exe == "lockapp.exe":
            body.update(title="(private app)" if excluded else "", text="")
            self.current = {"app": name, "title": "", "url": ""}
            key = f"{exe}|private|{locked}"
            if key != self.last_key or time.time() - self.last_sent > 30:
                self.last_key, self.last_text = key, ""
                self._send(body)
            return
        title = winapi.title(hwnd)
        key = f"{exe}|{title}"
        url = ""
        if exe in capture.BROWSERS:
            if self.url_cache[0] == key:
                url = self.url_cache[1]
            else:
                url = capture.browser_url(hwnd, exe)
                self.url_cache = (key, url)
        self.current = {"app": name, "title": title, "url": url}
        body.update(title=title, url=url)
        changed = key != self.last_key
        if (changed or time.time() - self.last_ocr > 20) and idle < 600 and capture.ocr_available():
            try:
                img = capture.window(hwnd)
                self.last_ocr = time.time()
                text = capture.ocr(img)[:6000]
                if text != self.last_text:
                    body["text"] = text
                    self.last_text = text
            except Exception as e:
                log.debug("window ocr: %s", e)
        if changed or "text" in body or time.time() - self.last_sent > 30:
            self.last_key = key
            self._send(body)

    def _send(self, body):
        self.last_sent = time.time()
        try:
            client.call("/api/mac/context", "POST", body, timeout=10)
        except Exception as e:
            log.debug("context: %s", e)


class Watcher:
    """Batsy: "tell me when the export finishes" -> this reads the screen every few seconds until it does."""
    shared: "Watcher"

    def __init__(self):
        self.watches: list[dict] = []
        self.last = 0.0

    @property
    def count(self) -> int:
        return len(self.watches)

    def add(self, wid: str, text: str, gone: bool):
        self.watches.append({"id": wid, "text": text, "gone": gone, "since": time.time()})
        ui.call(lambda: HUD_REF[0] and HUD_REF[0].flash(f"Watching your screen for “{text}”", "👁"))

    def clear(self):
        self.watches.clear()

    def check(self):
        if not self.watches or time.time() - self.last < 4:
            return
        self.last = time.time()
        self.watches = [w for w in self.watches if time.time() - w["since"] < 6 * 3600]
        seen = capture.ocr(capture.all_screens()).lower()
        for w in list(self.watches):
            if (w["text"].lower() in seen) != w["gone"]:
                self.watches.remove(w)
                try:
                    client.call("/api/mac/event", "POST", {"kind": "watch", "wid": w["id"], "text": w["text"]}, timeout=15)
                except Exception as e:
                    log.debug("watch event: %s", e)


Watcher.shared = Watcher()
HUD_REF: list = [None]

LOOKS_LIKE_ERROR = re.compile(
    r"(Traceback \(most recent call last\)|\b\w*(Error|Exception)\b[:(]|\berror(\[E\d+\])?:|\bfatal:|\bpanic(ked)?\b|"
    r"Segmentation fault|\bFAILED\b|command not found|No such file or directory|Permission denied|\bnpm ERR!|"
    r"\bat [\w.$<>]+\(.*:\d+(:\d+)?\)|undefined reference|cannot find|is not recognized as an internal or external "
    r"command|Access is denied|\bHRESULT\b|0x8[0-9A-Fa-f]{7})")


class ClipboardWatch:
    """Copy an error or a stack trace anywhere and Batsy offers to explain it (one click). Nothing is sent unless you
    click. Runs on the UI thread."""

    def __init__(self, hud, bar, ambient: Ambient):
        self.hud, self.bar, self.ambient = hud, bar, ambient
        self.seq = winapi.clipboard_seq()
        self.last_offered = ""

    def start(self):
        ui.root.after(1000, self._tick)

    def _tick(self):
        try:
            self._check()
        except Exception as e:
            log.debug("clipboard: %s", e)
        ui.root.after(1000, self._tick)

    def _check(self):
        seq = winapi.clipboard_seq()
        if seq == self.seq:
            return
        self.seq = seq
        if not config.get("smart_clipboard") or config.ambient_paused():
            return
        hwnd = winapi.foreground()
        exe = os.path.basename(winapi.process_path(hwnd)).lower()
        if exe in [x.lower() for x in config.get("excluded") or []] or winapi.pid_of(hwnd) == os.getpid():
            return
        try:
            s = ui.root.clipboard_get()
        except Exception:
            return
        if not (12 <= len(s) <= 30000) or s == self.last_offered or not LOOKS_LIKE_ERROR.search(s):
            return
        self.last_offered = s
        from batsywin.ui import Attachment

        def explain():
            self.bar.show(Attachment("text", text=s), prefill="What does this error mean, and how do I fix it?")
            self.bar.send()

        self.hud.offer("You copied an error. Click and Batsy explains it.", explain, "🐞")
