"""Keeps an eye on the Android phone plugged into this machine (adb): heat first, then the rest.

The phone's battery sensor lies (it has read 90 °C on a cool phone, and the HP's log shows 43 → 52 → 75 °C jumps), so a
reading is believed only when the phone's other sensors (processor, second battery sensor) agree. A sensor that
disagrees with all of them is logged as a glitch, never as an emergency.

  real heat (trusted sensors):   40 °C  warm      -> background apps closed, a quiet note
                                 45 °C  hot       -> apps closed, Batsy says "unplug it" out loud
                                 50 °C  critical  -> the same, every 5 minutes until it is unplugged or cooler
Also reported: battery under 15 % and not charging, a battery health flag that isn't "good" (once), a phone that was
there and vanished while hot (cable pulled: fine, noted).
This only reads the phone and closes ITS background apps (am kill-all). It never touches the printer.
"""
import logging
import re
import subprocess
import threading
import time

log = logging.getLogger("batsy.phonewatch")
LOOK = 30
WARM, HOT, CRITICAL = 40.0, 45.0, 50.0
GLITCH = 15.0   # the battery sensor this far from the others = it is lying
KILL_EVERY = 10 * 60


HP = "jonathan@10.10.10.4"
_where = {"hp": False}  # the phone is on this machine's USB, or on the HP's (where the calls are made from)


def _adb(*args: str, timeout: int = 15) -> str:
    cmd = ["adb", *args]
    if _where["hp"]:
        import shlex

        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", HP, " ".join(shlex.quote(a) for a in ["adb", *args])]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "").replace("\r", "")
    except (OSError, subprocess.SubprocessError):
        return ""


def attached() -> str:
    """The phone's serial: on this machine's USB first, else on the HP's."""
    for hp in (False, True):
        _where["hp"] = hp
        for line in _adb("devices").splitlines()[1:]:
            p = line.split()
            if len(p) == 2 and p[1] == "device":
                return p[0]
    _where["hp"] = False
    return ""


def read() -> dict:
    """{'bat': °C from the battery service, 'sensors': {name: °C from the thermal service}, 'level', 'charging', 'health'}"""
    b = _adb("shell", "dumpsys battery")
    out = {"sensors": {}}
    m = re.search(r"temperature:\s*(-?\d+)", b)
    out["bat"] = int(m.group(1)) / 10 if m else None
    m = re.search(r"level:\s*(\d+)", b)
    out["level"] = int(m.group(1)) if m else None
    out["charging"] = "USB powered: true" in b or "AC powered: true" in b
    m = re.search(r"health:\s*(\d+)", b)
    out["health"] = int(m.group(1)) if m else None
    for v, name in re.findall(r"Temperature\{mValue=(-?[\d.]+), mType=\d+, mName=(\w+)", _adb("shell", "dumpsys thermalservice")):
        v = float(v)
        if 5 < v < 120:  # (0.0 = a sensor that isn't there, such as USB)
            out["sensors"][name] = max(v, out["sensors"].get(name, 0))
    return out


def judge(r: dict) -> tuple[str, float | None, str]:
    """-> (level 'ok'|'warm'|'hot'|'critical', the temperature believed, note on a lying sensor or '')."""
    s = dict(r.get("sensors") or {})
    bat = r.get("bat")
    others = [v for k, v in s.items() if k.upper() not in ("BAT",)]  # REALBAT, AP, SKIN...
    note = ""
    if bat is not None and others and abs(bat - max(others)) >= GLITCH and bat > max(others):
        note = f"its battery sensor says {bat:.0f} °C but the others say {max(others):.0f} °C: a faulty sensor, ignored"
        trusted = others
    else:
        trusted = others + ([bat] if bat is not None else [])
    if not trusted:
        return "ok", bat, note
    t = max(trusted)
    return ("critical" if t >= CRITICAL else "hot" if t >= HOT else "warm" if t >= WARM else "ok"), t, note


def start(app) -> None:
    st = {"said": {}, "kill": 0.0, "seen": "", "hot_last": 0.0, "health": None}

    def say(kind: str, text: str, every: int, force: bool = False) -> None:
        if time.time() - st["said"].get(kind, 0) < every:
            return
        st["said"][kind] = time.time()
        log.warning("phonewatch: %s: %s", kind, text)
        try:
            app.announce(text, kind="phone", force=force)
        except Exception:
            log.exception("phonewatch announce")

    def loop():
        while True:
            time.sleep(LOOK)
            try:
                dev = attached()
                if not dev:
                    if st["seen"] and time.time() - st["hot_last"] < 300:
                        log.info("phonewatch: the phone was unplugged while it was hot: good")
                    if st["seen"]:
                        st["gone_since"] = st.get("gone_since") or time.time()
                    if st["seen"] and time.time() - st["gone_since"] > 180:
                        last = st.get("last") or {}
                        why = (" Its last reading was a false " + f"{last['bat']:.0f} °C from the battery sensor while the processor was at "
                               f"{max((v for k, v in (last.get('sensors') or {}).items() if k.upper() != 'BAT'), default=0):.0f} °C, "
                               "so it was most likely shut down by the faulty sensor." if (last.get("bat") or 0) >= 80 else "")
                        say("gone", f"The phone has gone off adb (last seen at {last.get('level', '?')} %, "
                            f"{'charging' if last.get('charging') else 'not charging'}).{why} Calls won't work until it's on and "
                            "plugged into the HP: hold its power button.", 6 * 3600, force=True)
                        st["seen"] = ""
                    continue
                st["gone_since"] = 0
                if dev != st["seen"]:
                    log.info("phonewatch: watching the phone %s", dev)
                    st["seen"] = dev
                r = read()
                st["last"] = r
                level, t, note = judge(r)
                if note:
                    say("glitch", f"Phone: {note}.", 3600)
                if level != "ok":
                    st["hot_last"] = time.time()
                    if time.time() - st["kill"] > KILL_EVERY:
                        st["kill"] = time.time()
                        _adb("shell", "am", "kill-all")
                        log.warning("phonewatch: %s at %.1f °C: closed the phone's background apps", level, t)
                    plug = " It's charging: unplug it." if r.get("charging") and level != "warm" else ""
                    if level == "critical":
                        say("critical", f"The phone is at {t:.0f} °C and other sensors agree. Unplug it and put it down somewhere hard "
                            f"and cool now. I closed its background apps.{plug}", 300, force=True)
                    elif level == "hot":
                        say("hot", f"The phone is hot, {t:.0f} °C. I closed its background apps.{plug}", 900, force=True)
                    else:
                        say("warm", f"The phone is warm, {t:.0f} °C. I closed its background apps.", 1800)
                if r.get("level") is not None and r["level"] <= 15 and not r.get("charging"):
                    say("low", f"The phone is at {r['level']} % and not charging.", 3600)
                if r.get("health") not in (None, 2, 1) and not note:
                    say("health", f"The phone's battery reports a health flag of {r['health']} (2 means good). Worth a look.", 6 * 3600)
            except Exception:
                log.exception("phonewatch")

    threading.Thread(target=loop, daemon=True, name="phonewatch").start()
    log.info("phonewatch: watching for a phone on adb")
