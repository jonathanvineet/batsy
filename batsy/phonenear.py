"""Is Jonathan's iPhone in the room? The Mac app listens for its Bluetooth signal (mac/…/PhoneNear.swift) and tells
Batsy here (POST /api/mac/presence {here}) when the phone leaves the Mac or comes back.

  left     he's away: Batsy keeps quiet on its own initiative (the same as the camera not seeing him), and the
           laptop's screen and cockpit go dark, and the room light goes off (back on when he returns, if it was on). Never while someone is using the laptop (a key or the mouse in the
           last minute) or the camera saw him in the last two minutes: then the phone was left elsewhere, not him.
  back     the laptop's screen comes on, the cockpit opens, and Batsy welcomes him back (with what he missed)

Nothing locks. config: [presence] phone_blackout = true (dark screens when he leaves), phone_away = true (count it).
"""
import logging
import shutil
import subprocess
import threading
import time

log = logging.getLogger("batsy.phonenear")

STATE = {"away": False, "since": 0.0, "dev": "", "dark": False, "light_was_on": False}
_lock = threading.Lock()


def away() -> bool:
    """The phone has left the room (and he didn't stay: see update)."""
    return bool(STATE["away"])


def _cfg(app, key: str, default=True) -> bool:
    try:
        v = app.cfg.get(f"presence.{key}")
        return default if v is None else bool(v)
    except (KeyError, TypeError, AttributeError):
        return default


def _screen(on: bool) -> bool:
    """The laptop's displays on or off (GNOME's power saving: no lock, nothing closed). X11 fallback: xset."""
    if shutil.which("busctl"):
        r = subprocess.run(["busctl", "--user", "set-property", "org.gnome.Mutter.DisplayConfig",
                            "/org/gnome/Mutter/DisplayConfig", "org.gnome.Mutter.DisplayConfig", "PowerSaveMode",
                            "i", "0" if on else "3"], capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            return True
        log.debug("busctl PowerSaveMode: %s", r.stderr.strip())
    if shutil.which("xset"):
        r = subprocess.run(["xset", "dpms", "force", "on" if on else "off"], capture_output=True, timeout=10)
        return r.returncode == 0
    return False


def _light(app, on: bool | None = None) -> bool | None:
    """The room light (home.lights, the first one): its state, or set it. None: no light, or it didn't answer."""
    try:
        from batsy import home

        ls = home.lights(app.cfg)
        if not ls:
            return None
        if on is None:
            return ls[0].state()
        return ls[0].set(on)
    except Exception as e:
        log.debug("light: %s", e)
        return None


def _someone_here(app) -> str:
    """Why the laptop shouldn't go dark even though the phone left ("" = nothing)."""
    try:
        from batsy import idle

        ms = idle.idle_ms()
        if ms is not None and ms < 60_000:
            return "the laptop is in use"
    except Exception:
        pass
    pr = getattr(app, "presence", None)
    if pr is not None and getattr(pr, "is_alive", lambda: False)() and time.time() - getattr(pr, "last_seen", 0) < 120:
        return "the camera sees you"
    return ""


def update(app, here: bool, dev: str = "mac") -> dict:
    """From the Mac app: the phone came back (here) or left."""
    log.info("phone presence from the %s: %s (now %s)", dev, "here" if here else "left", "away" if STATE["away"] else "here")
    with _lock:
        was = STATE["away"]
        if not here:
            if not _cfg(app, "phone_away"):
                return {"ok": True, "say": "Phone presence is off on the laptop."}
            why = _someone_here(app)
            if why:
                log.info("phone left the %s, but %s: not away", dev, why)
                return {"ok": True, "away": False, "say": f"Your phone left, but {why}."}
            if was:
                return {"ok": True, "away": True}
            STATE.update(away=True, since=time.time(), dev=dev)
            log.info("Jonathan's phone left the room (%s): away", dev)
            dark = False
            if _cfg(app, "phone_blackout"):
                ck = getattr(app, "cockpit", None)
                try:
                    if ck is not None and getattr(ck, "visible", False):
                        ck.close()
                except Exception as e:
                    log.debug("cockpit close: %s", e)
                dark = _screen(False)
                STATE["light_was_on"] = bool(_light(app))
                if STATE["light_was_on"]:
                    _light(app, False)
            STATE["dark"] = dark
            return {"ok": True, "away": True, "dark": dark}
        if not was:
            return {"ok": True, "away": False}
        gone = time.time() - STATE["since"]
        STATE.update(away=False, since=time.time())
        log.info("Jonathan's phone is back (%s) after %.0f min", dev, gone / 60)
    # back: everything on, then the welcome (outside the lock: it waits for Batsy to be free)
    if STATE.pop("dark", False) or _cfg(app, "phone_blackout"):
        _screen(True)
        ck = getattr(app, "cockpit", None)
        try:
            if ck is not None:
                ck.open(force=True)
        except Exception as e:
            log.debug("cockpit open: %s", e)
    STATE["dark"] = False
    if STATE.pop("light_was_on", False):  # the light comes back only if it was on when he left
        _light(app, True)
    pr = getattr(app, "presence", None)
    if gone >= 120 and pr is not None and hasattr(pr, "_greet"):
        threading.Thread(target=pr._greet, args=(gone,), daemon=True, name="phone-greet").start()
    return {"ok": True, "away": False, "back_after_s": round(gone)}
