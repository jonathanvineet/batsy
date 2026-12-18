"""What Batsy asks this PC to do (a long poll on /api/mac/wait): take a screenshot, show a notification, ask yes / no,
put text on the clipboard, open a page, say something, watch the screen. And the status for the tray menu."""
from __future__ import annotations

import logging
import threading
import time
import webbrowser

from batsywin import capture, client, config, speech, ui
from batsywin.ambient import Watcher

log = logging.getLogger("batsy.commands")


class State:
    connected = False
    error = ""
    status = ""
    batsy = ""
    playing = ""


class Loop:
    def __init__(self, hud, bar, notify):
        self.hud, self.bar, self.notify = hud, bar, notify
        self.after = ""
        self.first = True

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="commands").start()
        threading.Thread(target=self._status, daemon=True, name="status").start()

    def _loop(self):
        while True:
            try:
                me = client.who(fresh=not State.connected)
                if not me.get("owner"):  # a friend's PC: nothing to wait for (Batsy doesn't act on it)
                    State.connected, State.error = True, ""
                    State.batsy = f"friend mode ({me.get('name') or 'friend'})"
                    time.sleep(60)
                    State.connected = False  # (asks who again: the login may have changed)
                    continue
                r = client.call(f"/api/mac/wait?timeout=25&after={self.after}", timeout=45)
                State.connected, State.error = True, ""
                if r.get("last"):
                    self.after = r["last"]
                for c in r.get("cmds") or []:
                    # started fresh: what was queued before is old news
                    if self.first and time.time() - float(c.get("t") or 0) > 15:
                        continue
                    try:
                        self.handle(c)
                    except Exception:
                        log.exception("command %s", c.get("kind"))
                self.first = False
            except Exception as e:
                State.connected, State.error = False, str(e)
                time.sleep(5)

    def _status(self):
        while True:
            if client.friend():  # Batsy's status and Spotify are the owner's
                time.sleep(15)
                continue
            try:
                st = client.call("/api/status", timeout=15)
                b, sp = st.get("batsy") or {}, st.get("spotify") or {}
                State.batsy, State.status = b.get("state") or "", b.get("status") or ""
                State.playing = (sp.get("title", "") + (f" — {sp['artist']}" if sp.get("artist") else "")
                                 if sp.get("title") and sp.get("playing", True) else "")
            except Exception:
                pass
            time.sleep(15)

    def handle(self, c: dict):
        kind = c.get("kind")
        if kind == "shot":
            ui.call(self.hud.flash, "Batsy is looking at your screen", "👁")
            try:
                data = capture.jpeg(capture.screen(), max_edge=1800)
            except Exception as e:
                log.warning("shot: %s", e)
                data = b""
            client.call(f"/api/mac/shot?id={c.get('sid', '')}", "POST", raw=data, timeout=30)
        elif kind == "notify":
            body = c.get("body") or ""
            self.notify(c.get("title") or "Batsy", body)
            ui.call(self.hud.answer, "", body)
            if config.get("speak_here"):
                speech.say(body)
        elif kind == "confirm":
            cid, q = c.get("cid", "app"), c.get("question") or ""

            def answered(yes):
                threading.Thread(target=lambda: ui.call(self.hud.flash, client.answer(cid, yes) or "Okay."),
                                 daemon=True).start()

            self.notify("Batsy asks", q)
            ui.call(self.hud.confirm, q, answered)
            ui.call(lambda: self.bar.visible and self.bar.ask_confirm(cid, q))
        elif kind == "clipboard":
            text = c.get("text") or ""

            def put():
                ui.root.clipboard_clear()
                ui.root.clipboard_append(text)
                self.hud.flash(f"Copied from Batsy: {text[:60]}", "📋")

            ui.call(put)
        elif kind == "open":
            if c.get("url"):
                webbrowser.open(c["url"])
        elif kind == "say":
            speech.say(c.get("text") or "")
        elif kind == "watch":
            Watcher.shared.add(c.get("wid") or str(time.time()), c.get("text") or "", bool(c.get("gone")))
