"""The cockpit: everything at a glance on the laptop, full screen, when you leave the mouse and keyboard alone for a
few seconds (overlay.cockpit_seconds, default 5). Any key or mouse movement closes it at once, and it never takes the
keyboard, so nothing you type is lost.

What it shows (batsy/ui/cockpit.html):
  Batsy live      a waveform that moves with your voice (the mic) and Batsy's (each spoken sentence's loudness),
                  listening / thinking / speaking, what you said and what Batsy is saying
  Happening now   running jobs with their current step and progress, questions waiting for you, what just finished
  Connected       laptop, HP (AI), PC, printer, phones, Mac, iPad, lights: up or down, with what matters about each
  Widgets         printer, music, research, today's to-dos, recent files, Claude usage

Opening and closing follow GNOME's idle time (asked once a second, four times a second while it's open).
While it's open, Batsy's live conversation is drawn here instead of popping the overlay up over it.

With overlay.mode = "cockpit" (the default) there is no overlay at all: saying "Batsy" opens the cockpit, and
pictures, cards, the live camera and the 3D viewer show in its media panel. A touch closes the cockpit as always,
except while something is pinned there (a 3D model, the camera, a picture or card): then the mouse is yours to orbit
or look, and the panel's close button, "close it", or the usual linger time folds it away.
"""
import json
import logging
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger("batsy.cockpit")

LIVE = {"listen", "think", "say", "heard", "partial", "level", "status", "done", "quiet", "speakwave"}
MEDIA = {"image", "card", "model3d", "camera", "showcase", "saver", "frame", "measure"}


class Cockpit:
    def __init__(self, app):
        self.app = app
        secs = float(app.cfg.get("overlay.cockpit_seconds") or 0)
        self.idle_open = secs > 0  # opens by itself when you leave the laptop alone (0: only when Batsy needs it)
        self.after_ms = int((secs or 5) * 1000)
        self.opened_at = 0.0
        self.by_batsy = False  # opened for a conversation / something to show, not because you stepped away
        self.media: dict = {}  # what the media panel shows: image, card, camera, model
        self._linger: threading.Timer | None = None
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.visible = False
        self.wake = threading.Event()
        self._inhibit = (0.0, False)
        self._devices = (0.0, [])
        threading.Thread(target=self._watch, daemon=True, name="cockpit-idle").start()
        threading.Thread(target=self._feed, daemon=True, name="cockpit-feed").start()

    # --- the window ----------------------------------------------------------------------------------------------------
    def send(self, cmd: str, **kw) -> None:
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                import os

                env = dict(os.environ)
                plat = self.app.cfg.get("overlay").get("qt_platform") if hasattr(self.app, "cfg") else ""
                if plat:  # the same as the overlay (XWayland): otherwise it opened underneath it
                    env["QT_QPA_PLATFORM"] = plat
                if plat and getattr(self.app.overlay, "safe_gpu", False):
                    env["BATSY_SAFE_GPU"] = "1"
                from batsy.config import DATA_DIR

                err = open(DATA_DIR / "cockpit.log", "ab")
                self.proc = subprocess.Popen([sys.executable, "-m", "batsy.cockpit_window"], stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE, stderr=err, text=True, bufsize=1, env=env)
                err.close()
                threading.Thread(target=self._events, args=(self.proc,), daemon=True, name="cockpit-events").start()
            try:
                self.proc.stdin.write(json.dumps({"cmd": cmd, **kw}) + "\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError):
                self.proc = None

    def _events(self, proc) -> None:
        """What the window tells us: a 3D model shown / closed, a click-to-measure, the media panel closed."""
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            try:
                kind = ev.get("event")
                if kind == "model":
                    if ev.get("on"):
                        self.media["model"] = True
                        self.keep()
                        self.open(force=True, by_batsy=True)
                    else:
                        self.media.pop("model", None)
                elif kind == "measured":
                    cb = getattr(self.app.overlay, "on_viewer_event", None)
                    if cb:
                        cb(ev)
                elif kind == "media_closed":  # the close button on the panel
                    self.media.clear()
                    self._fold_if_busy_elsewhere()
            except Exception:
                log.exception("cockpit event %s", ev)

    # --- the media panel (cockpit mode: everything the overlay used to show) -----------------------------------------
    def media_shown(self, cmd: str, kw: dict) -> None:
        if cmd == "fresh":  # the wake word: last turn's picture and card go (a live camera or model stays)
            self.media.pop("image", None)
            self.media.pop("card", None)
        elif cmd == "camera":
            if kw.get("on"):
                self.media["camera"] = True
            else:
                self.media.pop("camera", None)
        else:
            self.media[cmd] = True

    def pinned(self) -> bool:
        return bool(self.media)

    def keep(self) -> None:
        """Batsy is busy again: don't fold away."""
        if self._linger:
            self._linger.cancel()
            self._linger = None

    def linger(self, secs: float) -> None:
        """A turn ended: stay up a moment (longer with a picture, a few minutes with a model or the camera), then
        let the media go and, if you're using the laptop, get out of the way."""
        self.keep()
        if self.media.get("model") or self.media.get("camera"):
            secs = max(secs, 180)
        elif self.media:
            secs = max(secs, float(self.app.cfg.get("overlay.linger_media_seconds") or 30))
        self._linger = threading.Timer(secs, self._linger_end)
        self._linger.daemon = True
        self._linger.start()

    def _linger_end(self) -> None:
        live = getattr(self.app.overlay, "live", {}) or {}
        if live.get("state") not in ("idle", None):
            return  # talking again: that turn's own "done" sets a new timer
        self.hide_media()

    def hide_media(self, camera: bool = False) -> None:
        """Picture, card and model off the panel (the live camera stays until it's closed, unless camera=True)."""
        cam = self.media.get("camera") and not camera
        self.media = {"camera": True} if cam else {}
        self.send("media_clear", camera=not cam)
        self._fold_if_busy_elsewhere()

    def _fold_if_busy_elsewhere(self) -> None:
        """Opened for Batsy while you were using the laptop: close again. (Away from it, it's just the cockpit.)"""
        if not self.visible or not self.by_batsy or self.pinned():
            return
        from batsy import idle

        ms = idle.idle_ms()
        if ms is None or ms < self.after_ms or not self.idle_open:
            self.close()

    def good_night(self) -> None:
        """Good night: the cockpit goes to night mode (black, a dim clock) and stays up over the desktop. Closing it
        showed the windows behind with the overlay floating on top. It ends when you touch the laptop, when the camera
        sees you come back after being away, or at 7 in the morning (end_night)."""
        import datetime as dt

        now = dt.datetime.now()
        morning = now.replace(hour=7, minute=0, second=0, microsecond=0)
        if morning <= now:
            morning += dt.timedelta(days=1)
        self.night = True
        self.asleep_until = morning.timestamp()
        if not self.visible:
            self.open(force=True)
        self.send("night", on=True)
        log.info("cockpit: night mode until %s", morning.strftime("%a %H:%M"))

    def end_night(self, why: str) -> None:
        if not getattr(self, "night", False):
            return
        self.night, self.asleep_until = False, 0
        self.send("night", on=False)
        log.info("cockpit: night mode over (%s)", why)

    def blackout(self, on: bool) -> None:
        """He's away (roomwatch.py): pure black over everything, the display itself stays on. Off: the black lifts
        (the cockpit stays if it was open, as after any time away)."""
        self.dark = on
        self._stay_awake(on)
        if on and not self.visible:
            self.open(force=True)
        self.send("blackout", on=on)
        log.info("cockpit: blackout %s", "on" if on else "off")

    _awake = None

    def _stay_awake(self, on: bool) -> None:
        """While it's black, GNOME mustn't switch the display off by itself (after its idle minutes): then coming
        back would just snap on instead of fading in. The display stays on showing black; released when he's back."""
        import shutil

        if on and self._awake is None and shutil.which("gnome-session-inhibit"):
            self._awake = subprocess.Popen(["gnome-session-inhibit", "--inhibit", "idle", "--reason",
                                            "Batsy: away, the screen is black", "sleep", "43200"],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif not on and self._awake is not None:
            self._awake.terminate()
            self._awake = None

    def open(self, force: bool = False, by_batsy: bool = False) -> None:
        if self.visible or not (force or self._allowed()):
            return
        self.by_batsy = by_batsy
        self.opened_at = time.time()
        if getattr(self.app.overlay, "mode", "") != "cockpit":
            try:  # you've stepped away: whatever the overlay was showing makes way for the cockpit
                self.app.overlay.hide()
            except Exception:
                pass
        self._holo_key = ""
        data = payload(self.app)
        self._holo(data)
        self.send("data", **data)  # the picture first, then the window: no blank frame
        live = dict(getattr(self.app.overlay, "live", {}) or {})
        self.send("state", state=live.get("state", "idle"), you=live.get("you", ""), said=live.get("said", ""))
        self.send("night", on=bool(getattr(self, "night", False)))
        self.send("blackout", on=bool(getattr(self, "dark", False)))
        self.send("show")
        self.visible = True
        self.wake.set()
        log.info("cockpit open")

    def show_files(self, paths: list, title: str = "") -> None:
        """Files you asked to open, as big previews on the cockpit (not the overlay): a picture of each (3D models
        rendered), its name and, for a model, its size in mm. Tap to close."""
        import base64

        from batsy import file_preview

        items = []
        for p in paths:
            p = Path(p)
            item = {"name": p.stem.replace("_", " "), "kind": file_preview.kind(p)}
            try:
                t = file_preview.thumb(p)
                if t:
                    item["thumb"] = "data:image/png;base64," + base64.b64encode(t.read_bytes()).decode()
                if item["kind"] == "model" and p.suffix.lower() == ".stl":
                    import trimesh

                    item["size"] = " × ".join(f"{x:g}" for x in trimesh.load(p, force="mesh").extents.round(1)) + " mm"
            except Exception as e:
                log.warning("cockpit preview of %s: %s", p.name, e)
            items.append(item)
        self.open(force=True)
        self.send("files", title=title, items=items)

    def show_call(self, title: str, summary: str, said: list) -> None:
        """After a phone call: what happened, big, with the conversation under it. Tap to close."""
        self.open(force=True)
        self.send("call", title=title, summary=summary, said=[list(x) for x in said])

    def close(self) -> None:
        if not self.visible:
            return
        self.keep()
        self.by_batsy = False
        if self.media and not self.media.get("camera"):
            self.media = {}
            self.send("media_clear", camera=True)
        self.visible = False
        self.send("hide")
        log.info("cockpit closed")

    def _allowed(self) -> bool:
        """Not over a video, a presentation or a call (something holding the screen awake), not while the overlay is
        showing you a picture / card / 3D model, and not when the screen is locked."""
        ov = self.app.overlay
        if getattr(ov, "mode", "") != "cockpit" and getattr(ov, "has_media", False) and \
                time.time() - getattr(ov, "last_active", 0) < 120:
            return False
        if getattr(self.app, "saver_on", False):
            return False
        t, inhibited = self._inhibit
        if time.time() - t > 10:
            inhibited = _idle_inhibited()
            if _gdbus_bool(["--dest", "org.gnome.ScreenSaver", "--object-path", "/org/gnome/ScreenSaver",
                            "--method", "org.gnome.ScreenSaver.GetActive"]):
                inhibited = True  # locked
            self._inhibit = (time.time(), inhibited)
        return not inhibited

    # --- when: GNOME tells us (idle for N s / you're back) ---------------------------------------------------------
    def _watch(self) -> None:
        # GNOME's idle monitor ties a watch to the connection that made it, so a one-off `gdbus call` can't hold one
        # (it vanishes as the call exits). Asking for the idle time is a tiny call: once a second while closed, four
        # times a second while open, so it's gone within a quarter second of you touching anything.
        while True:
            try:
                self._watch_polling()
            except Exception:
                log.exception("cockpit idle check")
                time.sleep(5)

    def _watch_polling(self) -> None:
        from batsy import idle

        while True:
            ms = idle.idle_ms()
            if getattr(self, "night", False) and time.time() >= self.asleep_until:
                self.end_night("morning")  # 7 am: the normal cockpit (the camera's welcome doubles as good morning)
            if ms is not None:
                touched_since_open = time.time() - ms / 1000 > self.opened_at + 0.5
                if ms < 1000 and touched_since_open:
                    self.end_night("you touched the laptop")
                    if getattr(self, "dark", False):  # away's black screen lifts at once (roomwatch hears it next)
                        self.dark = False
                        self._stay_awake(False)
                        self.send("blackout", on=False)
                    if self.visible and not self.pinned():  # a model / camera / picture keeps the mouse for itself
                        live = getattr(self.app.overlay, "live", {}) or {}
                        if self.by_batsy and live.get("state") not in ("idle", None):
                            self.app.overlay.muted = True  # this request mustn't pop it back up
                        self.close()
                elif (self.idle_open and ms >= self.after_ms) or getattr(self, "night", False) or getattr(self, "dark", False):
                    self.open(force=getattr(self, "night", False) or getattr(self, "dark", False))
            time.sleep(0.25 if self.visible else 1.0)

    # --- what: the whole picture, refreshed while it's open ----------------------------------------------------------
    def _feed(self) -> None:
        while True:
            self.wake.wait(2)
            self.wake.clear()
            if self.visible:
                try:
                    data = payload(self.app)
                    self._holo(data)
                    sig = self._sig(data)
                    if sig != self._last_sig or time.time() - self._last_sent > 12:  # nothing new: the window already shows it
                        self._last_sig, self._last_sent = sig, time.time()
                        self.send("data", **data)
                except Exception:
                    log.exception("cockpit data")

    _last_sig, _last_sent = "", 0.0
    _holo_key = ""

    def _holo(self, data: dict) -> None:
        """The shape of the print (the hologram) goes to the window once per print, not with every update."""
        h = data.get("holo") or {}
        if h.get("key") and h["key"] != self._holo_key and not h.get("building"):
            try:
                from batsy import printshape

                full = printshape.current(full=True)
                if full.get("shape"):
                    self.send("holo", key=full["key"], shape=full["shape"])
                    self._holo_key = full["key"]
            except Exception:
                log.exception("cockpit holo")

    @staticmethod
    def _sig(data: dict) -> str:
        """What would look different in the window: not the timestamp, a CPU reading that moved a few percent, or a temperature
        that moved a degree."""
        import hashlib

        d = {k: v for k, v in data.items() if k != "t"}
        d["machines"] = [{**m, "cpu": round((m.get("cpu") or 0) / 10), "ram": round((m.get("ram") or 0) / 10)}
                         for m in d.get("machines") or []]
        pr = dict(d.get("printer") or {})
        pr.pop("cam", None)  # (a new picture every second is not "something changed")
        for k in ("hotend", "bed", "remaining_s"):
            if pr.get(k) is not None:
                pr[k] = round(pr[k] / (60 if k == "remaining_s" else 5))
        d["printer"] = pr
        return hashlib.blake2b(json.dumps(d, default=str, sort_keys=True).encode(), digest_size=8).hexdigest()

    def devices(self) -> list[dict]:
        """Everything Batsy can reach, up or down (Tailscale peers, the lights), refreshed every 20 s."""
        t, cached = self._devices
        if time.time() - t < 20:
            return cached
        out = []
        try:
            d = json.loads(subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True,
                                          timeout=5).stdout)
            mine = d.get("Self", {}).get("UserID")
            import datetime as dt

            for p in (d.get("Peer") or {}).values():
                if p.get("UserID") != mine:
                    continue  # friends' devices shared with you: not yours to watch
                seen = p.get("LastSeen") or ""
                if not p.get("Online") and seen[:4].isdigit() and \
                        (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(seen.replace("Z", "+00:00"))).days > 14:
                    continue  # gone for weeks (an old phone): not worth a dot
                name = (p.get("DNSName") or "").split(".")[0] or p.get("HostName") or ""
                kind = (p.get("OS") or "").lower()
                out.append({"name": _nice(name, kind), "kind": kind, "online": bool(p.get("Online")),
                            "seen": p.get("LastSeen", "")[:16]})
        except Exception as e:
            log.debug("tailscale: %s", e)
        hub = getattr(self.app, "hub", None)
        usb = getattr(hub, "usb", None) or {}
        if usb.get("phone") and usb.get("reverse") and time.time() - usb.get("checked", 0) < 30:
            # the Android phone on the USB cable talks to Batsy without Tailscale: it's here, whatever Tailscale says
            phones = sorted((x for x in out if x["kind"] == "android"), key=lambda x: x.get("seen", ""), reverse=True)
            if phones:
                phones[0].update(online=True, via="USB")
            else:
                out.append({"name": "Android phone", "kind": "android", "online": True, "via": "USB"})
        out.sort(key=lambda x: (not x["online"], x["name"]))
        self._devices = (time.time(), out)
        return out


def payload(app) -> dict:
    """Everything the cockpit shows: the phone app's picture (machines, printer, music, Claude, Batsy, to-dos),
    plus jobs with their steps, research, devices and recent files."""
    from batsy import activity

    hub = getattr(app, "hub", None)
    base = {}
    if hub is not None:
        try:
            base = hub.status()
        except Exception as e:
            log.debug("hub status: %s", e)
    snap = activity.snapshot()
    out = {"t": time.time(), "machines": base.get("machines", []), "printer": base.get("printer"),
           "music": base.get("spotify"), "claude": base.get("claude"), "batsy": base.get("batsy", {}),
           "filament": base.get("filament"),  # the spools on the printer card (filament.py)
           "jobs": [a for a in snap["agents"] if a.get("kind") != "monitor"], "asks": snap.get("asks", []),
           "done": snap.get("done", [])[:4], "devices": app.cockpit.devices() if getattr(app, "cockpit", None) else []}
    try:
        from batsy import presence

        out["private"] = presence.private()
    except Exception:
        pass
    try:  # the print as a hologram: which layer it is on (the shape itself is sent once per print: Cockpit._holo)
        from batsy import printshape

        out["holo"] = printshape.current()
    except Exception as e:
        log.debug("holo: %s", e)
    try:  # the wall behind the glass: your own pictures (data/wallpapers), turning slowly; the printer's layer and live picture
        from batsy import presence, timelapse, webui
        from batsy.config import DATA_DIR

        out["wallpapers"] = [f"{webui.file_url(f)}?v={int(f.stat().st_mtime)}" for f in sorted((DATA_DIR / "wallpapers").glob("*"))
                             if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]
        pr = out.get("printer")
        if pr:
            pr["layer"] = timelapse.info()
            if not out.get("private"):
                fp = presence.frame_path()
                if fp.exists() and time.time() - fp.stat().st_mtime < 30:
                    pr["cam"] = f"{webui.file_url(fp)}?v={int(fp.stat().st_mtime)}"
    except Exception as e:
        log.debug("wallpapers/cam: %s", e)
    try:
        from batsy import research

        r = research.active()
        out["research"] = {"active": r and {"name": r["name"], "notes": len(research.items(r["id"], "note")),
                                            "sources": len(research.items(r["id"], "source"))},
                           "all": [{"name": x["name"], "notes": x["notes"], "sources": x["sources"]}
                                   for x in research.all_research()[:4]]}
    except Exception as e:
        log.debug("research: %s", e)
    try:  # things you're keeping track of (tracker.py): the next date, the deadline, the repo
        from batsy import tracker

        out["tracking"] = [tracker.status(t) for t in tracker.active()]
    except Exception as e:
        log.debug("tracking: %s", e)
    try:  # parcels on their way (parcels.py): shown in their own Orders panel
        from batsy import parcels

        out["parcels"] = parcels.cockpit()
    except Exception as e:
        log.debug("parcels: %s", e)
    try:  # the company (batsy/shop/): the queue, what's printing, the month's money
        from batsy.shop import reports as shop_reports

        out["shop"] = shop_reports.cockpit()
    except Exception as e:
        log.debug("shop: %s", e)
    try:
        from batsy import received

        out["files"] = [{"name": r["name"], "who": r["sender"] or "", "kind": r["kind"] or "", "t": r["received"]}
                        for r in received.all_rows(limit=4)]
    except Exception as e:
        log.debug("files: %s", e)
    return out


def _nice(name: str, kind: str) -> str:
    n = name.lower()
    return {"workstation": "This laptop", "c": "Mac", "jebas-a50": "Android phone", "iphone-11": "iPhone",
            "jonathans-ipad": "iPad"}.get(n) or name


def _idle_inhibited() -> bool:
    """Something is holding the screen awake (a video, a presentation, a call). Spotify's desktop app takes a "Video Wake
    Lock" just by being open, so it doesn't count: otherwise the cockpit never opened while music was on."""
    import re

    def gd(obj: str, method: str) -> str:
        try:
            return subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.SessionManager", "--object-path", obj,
                                   "--method", method], capture_output=True, text=True, timeout=3).stdout
        except Exception:
            return ""

    for path in re.findall(r"'(/org/gnome/SessionManager/Inhibitor\d+)'", gd("/org/gnome/SessionManager",
                                                                           "org.gnome.SessionManager.GetInhibitors")):
        m = "org.gnome.SessionManager.Inhibitor."
        flags = re.search(r"uint32 (\d+)", gd(path, m + "GetFlags"))
        if not flags or not int(flags.group(1)) & 8:
            continue  # not an idle inhibitor
        who = (gd(path, m + "GetAppId") + gd(path, m + "GetReason")).lower()
        if "spotify" in who or "idle-inhibit" in who:  # (mutter's own entry for a Wayland client: a video player says so itself)
            continue
        return True
    return False


def _gdbus_bool(args: list[str]) -> bool:
    try:
        out = subprocess.run(["gdbus", "call", "--session", *args], capture_output=True, text=True, timeout=3).stdout
        return "true" in out
    except (OSError, subprocess.SubprocessError):
        return False
