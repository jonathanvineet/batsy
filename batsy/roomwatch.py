"""Is Jonathan in the room? One place decides, from things that can't misfire on their own (no camera: the room
is dark when he walks in):

  his iPhone   the Mac hears it over Bluetooth (mac/…/PhoneNear.swift -> POST /api/mac/presence {phone, idle})
  the Mac      seconds since a key or the mouse there (the same message, every 10 s; a number, nothing typed)
  the laptop   seconds since a key or the mouse (GNOME)
  home         an iPhone Shortcuts automation: "When I leave home" / "When I arrive home" -> POST /api/web/remote
               {"action": "home", "home": false|true}  (see docs in mac/README or the menu)

  away   left home, or: the phone left the room AND nobody touched the Mac or the laptop for 2 minutes
         -> both screens go black (a black picture over everything: the displays stay on, nothing switches off),
            the room light goes off
  back   arrived home, the phone is back, or a key / the mouse on either computer
         -> the black lifts, the light comes back on if it was on, a welcome if he was gone 2 min or more

Nothing locks. [presence] auto_dark = false turns it off; away_idle (default 120) is the "nobody touched" time.
Good night's night mode is left alone.
"""
import logging
import threading
import time

log = logging.getLogger("batsy.roomwatch")

STATE = {"away": False, "since": 0.0, "light_was_on": False}
PHONE = {"here": None, "t": 0.0}     # None: no phone set up on the Mac / Bluetooth presence off
HOME = {"home": None, "t": 0.0}      # None: no Shortcuts automation heard yet
MAC = {"idle": None, "t": 0.0}
_lock = threading.Lock()


def away() -> bool:
    return bool(STATE["away"])


def _cfg(app, key, default):
    try:
        v = app.cfg.get(f"presence.{key}")
        return default if v is None else v
    except (KeyError, TypeError, AttributeError):
        return default


def from_mac(app, body: dict, dev: str = "mac") -> dict:
    """The Mac's message: {idle} every 10 s, {phone: "here" | "left" | null} with it, {touched} at once."""
    now = time.time()
    if body.get("idle") is not None:
        try:
            MAC.update(idle=float(body["idle"]), t=now)
        except (TypeError, ValueError):
            pass
    if body.get("touched"):
        MAC.update(idle=0.0, t=now)
    if "phone" in body:
        here = {"here": True, "left": False}.get(body.get("phone"))
        if here != PHONE["here"]:
            log.info("phone (heard by the %s): %s", dev, {True: "here", False: "left", None: "off"}[here])
            PHONE.update(here=here, t=now)
    tick(app)
    return {"ok": True, "away": away()}


def from_home(app, home: bool) -> dict:
    HOME.update(home=bool(home), t=time.time())
    log.info("iPhone automation: %s home", "arrived" if home else "left")
    tick(app)
    return {"ok": True, "say": ("Welcome home." if home else "See you later.") if _cfg(app, "auto_dark", True) else "",
            "away": away()}


def _mac_idle():
    if MAC["idle"] is not None and time.time() - MAC["t"] < 40:
        return MAC["idle"] + (time.time() - MAC["t"])
    return None  # the Mac app isn't running / the Mac is asleep: it can't say he's using it


def _laptop_idle():
    try:
        from batsy import idle

        ms = idle.idle_ms()
        return None if ms is None else ms / 1000
    except Exception:
        return None


def _lights(app, on: bool) -> None:
    """The room light (home.lights, its ESP32 is slow on Wi-Fi) and the LED lamp. Leaving: both off, remembering what
    was on (a light that doesn't answer counts as on: switch it off anyway). Back: what was on comes back on."""
    def run():
        try:
            from batsy import home

            ls = home.lights(app.cfg)
        except Exception:
            ls = []
        for l in ls[:1]:
            for attempt in range(3):
                try:
                    if not on:
                        was = l.state()
                        if attempt == 0:
                            STATE["light_was_on"] = was is not False
                        if was is False:
                            log.info("light: already off")
                            break
                        got = l.set(False)
                    else:
                        if not STATE.get("light_was_on"):
                            break
                        got = l.set(True)
                    if got is on:
                        log.info("light %s", "on" if on else "off")
                        break
                    log.info("light didn't answer (try %d)", attempt + 1)
                except Exception as e:
                    log.info("light: %s (try %d)", e, attempt + 1)
                time.sleep(3)
        try:
            from batsy import ledlamp

            if ledlamp.configured(app.cfg):
                if not on:  # the neon lamp never answers: always off (it may have been switched on from its own app)
                    st = dict(ledlamp._state())
                    STATE["lamp_was_on"] = bool(st.get("on"))
                    STATE["lamp_before"] = st  # its effect / colour, to bring back exactly
                    for attempt in range(3):
                        err = ledlamp.power(app.cfg, False)
                        log.info("LED lamp off%s", f": {err} (try {attempt + 1})" if err else "")
                        if not err:
                            break
                        time.sleep(5)
                elif STATE.get("lamp_was_on"):
                    st = STATE.get("lamp_before") or {}
                    if st.get("ambient") and st.get("scene"):
                        err = ledlamp.scene(app.cfg, st["scene"])
                    elif st.get("ambient"):
                        err = ledlamp.ambient(app.cfg, None, st.get("level"), st.get("fade"), st.get("scene"))
                    elif st.get("mode"):
                        err = ledlamp.set_effect(app.cfg, st["mode"])
                    elif st.get("rgb"):
                        err = ledlamp.set_colour(app.cfg, tuple(st["rgb"]), st.get("level"))
                    else:
                        err = ledlamp.power(app.cfg, True)
                    log.info("LED lamp on%s", f": {err}" if err else "")
        except Exception as e:
            log.info("LED lamp: %s", e)

    threading.Thread(target=run, daemon=True, name="away-lights").start()


def _black(app, on: bool) -> None:
    ck = getattr(app, "cockpit", None)
    if ck is not None:
        try:
            ck.blackout(on)
        except Exception as e:
            log.warning("laptop blackout: %s", e)
    try:
        from batsy import macapi

        macapi.send("blackout", "mac", on=on)
    except Exception as e:
        log.debug("mac blackout: %s", e)


def _go(app, why: str) -> None:
    STATE.update(away=True, since=time.time())
    log.info("away (%s): screens black", why)
    _black(app, True)
    _lights(app, False)


def _back(app, why: str) -> None:
    gone = time.time() - STATE["since"]
    STATE.update(away=False, since=time.time())
    log.info("back (%s) after %.0f min", why, gone / 60)
    if HOME["home"] is False:
        HOME["home"] = None  # (so "left home" doesn't send him away again straight after)
    _black(app, False)
    _lights(app, True)
    pr = getattr(app, "presence", None)
    if gone >= 120 and pr is not None and hasattr(pr, "_greet"):
        threading.Thread(target=pr._greet, args=(gone,), daemon=True, name="back-greet").start()


def tick(app) -> None:
    with _lock:
        if not _cfg(app, "auto_dark", True):
            if STATE["away"]:
                _back(app, "turned off")
            return
        ck = getattr(app, "cockpit", None)
        if ck is not None and getattr(ck, "night", False):  # good night: night mode owns the screen
            return
        lap, mac = _laptop_idle(), _mac_idle()
        if STATE["away"]:
            since = STATE["since"]
            if HOME["home"] is True and HOME["t"] > since:
                _back(app, "you arrived home")
            elif PHONE["here"] is True and PHONE["t"] > since:
                _back(app, "your phone is back")
            elif lap is not None and lap < 3:
                _back(app, "you touched the laptop")
            elif mac is not None and mac < 3:
                _back(app, "you touched the Mac")
            return
        if HOME["home"] is False and time.time() - HOME["t"] < 30:
            _go(app, "you left home")
            return
        limit = float(_cfg(app, "away_idle", 120))
        if PHONE["here"] is False and lap is not None and lap >= limit and (mac is None or mac >= limit):
            _go(app, f"phone left the room, nothing touched for {int(limit)} s")


def start(app) -> None:
    def loop():
        while True:
            time.sleep(2)
            try:
                tick(app)
            except Exception:
                log.exception("roomwatch")

    threading.Thread(target=loop, daemon=True, name="roomwatch").start()
