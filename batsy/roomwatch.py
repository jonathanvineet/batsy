"""Is Jonathan in the room? One place decides, from things that can't misfire on their own (no camera: the room
is dark when he walks in):

  his iPhone   the Mac hears it over Bluetooth (mac/…/PhoneNear.swift -> POST /api/mac/presence {phone, idle})
  the Mac      seconds since a key or the mouse there (the same message, every 10 s; a number, nothing typed)
  the laptop   seconds since a key or the mouse (GNOME)
  home         an iPhone Shortcuts automation: "When I leave home" / "When I arrive home" -> POST /api/web/remote
               {"action": "home", "home": false|true}  (see docs in mac/README or the menu)

  away   left home, or: the phone left the room AND nobody touched the Mac or the laptop for 2 minutes
         -> both screens go black (a black picture over everything: the displays stay on, nothing switches off),
            the neon lamp goes off
  back   arrived home, the phone is back, or a key / the mouse on either computer
         -> the black lifts, the lamp comes back as it was, a welcome if he was gone 2 min or more

Nothing locks. [presence] auto_dark = false turns it off; away_idle (default 120) is the "nobody touched" time.
Good night's night mode is left alone.
"""
import logging
import threading
import time

log = logging.getLogger("batsy.roomwatch")

STATE = {"away": False, "since": 0.0}
PHONE = {"here": None, "t": 0.0}     # None: no phone set up on the Mac / Bluetooth presence off
HOME = {"home": None, "t": 0.0}      # None: no Shortcuts automation heard yet
MAC = {"idle": None, "t": 0.0}
_lock = threading.Lock()


def _dark() -> bool:
    """Evening, night or early morning: coming in, the room light should come on even if it was off when he left."""
    h = time.localtime().tm_hour
    return h >= 18 or h < 6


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


def _entrance_cfg(app) -> tuple[int, float]:
    """The chosen running-light effect and how long it plays: set by trying them (web remote "entrance"), saved in
    DATA_DIR/entrance.json; [presence] entrance_effect / entrance_seconds otherwise."""
    import json

    from batsy.config import DATA_DIR

    try:
        d = json.loads((DATA_DIR / "entrance.json").read_text())
    except (OSError, ValueError):
        d = {}
    return int(d.get("effect", _cfg(app, "entrance_effect", 0)) or 0), float(d.get("seconds", _cfg(app, "entrance_seconds", 4)))


def set_entrance(effect=None, seconds=None) -> None:
    import json

    from batsy.config import DATA_DIR

    f = DATA_DIR / "entrance.json"
    try:
        d = json.loads(f.read_text())
    except (OSError, ValueError):
        d = {}
    if effect is not None:
        d["effect"] = int(effect)
    if seconds is not None:
        d["seconds"] = float(seconds)
    f.write_text(json.dumps(d))


def entrance(app, st: dict | None = None) -> str | None:
    """Coming back: the dramatic way in. The lamp's running-light effect ([presence] entrance_effect, one of its
    built-in effects by number: it lights one stretch running the length of the strip) for entrance_seconds, then
    the light comes on: what it was showing before (st), or simply on. None when it worked, else what went wrong."""
    from batsy import ledlamp

    n, secs = _entrance_cfg(app)
    if n > 0:
        err = ledlamp.set_effect(app.cfg, n)
        if err:
            log.info("entrance effect %d: %s", n, err)
        else:
            time.sleep(secs)
    st = st or {}
    if st.get("on") and st.get("ambient") and st.get("scene"):
        return ledlamp.scene(app.cfg, st["scene"])
    if st.get("on") and st.get("ambient"):
        return ledlamp.ambient(app.cfg, None, st.get("level"), st.get("fade"), None)
    if st.get("on") and st.get("mode") and st["mode"] != n:
        return ledlamp.set_effect(app.cfg, st["mode"])
    if st.get("on") and st.get("rgb"):
        return ledlamp.set_colour(app.cfg, tuple(st["rgb"]), st.get("level"))
    return ledlamp.power(app.cfg, True)


def _lights(app, on: bool) -> None:
    """The neon lamp. Leaving: off (always: it may have been switched on from its own app). Back: the entrance,
    then the light on (as it was, if it was on)."""
    def run():
        try:
            from batsy import ledlamp

            if not ledlamp.configured(app.cfg):
                return
            if not on:  # the neon lamp never answers: always off (it may have been switched on from its own app)
                st = dict(ledlamp._state())
                if not STATE.get("lamp_pending"):  # (a second "away" while still away saw it already off, and forgot it had been on)
                    STATE["lamp_was_on"] = bool(st.get("on"))
                    STATE["lamp_before"] = st  # its effect / colour, to bring back exactly
                    STATE["lamp_pending"] = True
                for attempt in range(3):
                    err = ledlamp.power(app.cfg, False)
                    log.info("LED lamp off%s", f": {err} (try {attempt + 1})" if err else "")
                    if not err:
                        break
                    time.sleep(5)
            elif STATE.get("lamp_was_on") or _dark():  # (the neon lamp is the room light: coming in after dark, it comes on)
                STATE["lamp_pending"] = False
                # (it was off: just on, not its old colour)
                err = entrance(app, (STATE.get("lamp_before") or {}) if STATE.get("lamp_was_on") else None)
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
        if time.time() - STATE["since"] < 90 and STATE["since"]:  # just came back: not away again straight away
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
