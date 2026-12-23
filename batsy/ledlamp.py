"""The LED lamp (a neon strip, Bluetooth name "LEDDMX-03-xxxx"): colours, moods, ~110 effects, and by default a very slow colour drift.

Mapped on the real lamp with the camera as the sensor. One BLE characteristic, FFE1 (service FFE0); every command is a 9-byte frame
7B FF <op> <a> <b> <c> <d> FF BF :

    power   op 04   a = 01 on / 00 off
    colour  op 07   a,b,c,d = G, R, B, 00     (green first!). A colour switches a running built-in effect back to a static colour.
    effect  op 03   a = effect number 1..~110 (the lamp's own animations; they are fast)

The default is *ambient*: Batsy itself walks the hue a degree or two every few seconds (a full turn of the colour wheel takes
~11 minutes), so the lamp is always slowly changing colour and never jumps. Scenes ("sunset", "ocean", "forest" ...) are the same drift
held inside a range of hues; "focus", "reading", "movie", "sleep" are fixed colours. Brightness is applied to the colour itself (the lamp's own
brightness byte shows no effect), so it works in every mode but the lamp's built-in effects.

The lamp takes one phone at a time: Batsy connects when it has something to say and lets go ~20 s later so the LED Lamp app can have it back; while
the ambient drift runs it keeps the connection. The lamp never answers, so what Batsy last told it is kept in DATA_DIR/ledlamp.json.

    "turn the neon light red"  "led lamp sunset"  "led lamp slower"  "neon light at 30 percent"  "dark teal"  "next effect"
"""
import asyncio
import colorsys
import json
import logging
import random
import re
import threading
import time

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.ledlamp")

SERVICE_CHAR = "0000ffe1-0000-1000-8000-00805f9b34fb"
NAME_PREFIX = "LEDDMX"
IDLE_DISCONNECT = 20.0      # s without a command (and no drift running): let go of the lamp, the phone app can connect again
MAX_EFFECT = 110
TICK = 0.5                  # s between two steps of the drift (tiny steps: ~0.3 degrees of hue, about one level of one colour channel)
DEFAULT_FADE = 180.0        # s a ~100 degree stretch of the colour wheel takes: a full turn is ~11 minutes
STATE = DATA_DIR / "ledlamp.json"

COLOURS = {
    "red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255), "white": (255, 255, 255), "warm white": (255, 170, 80),
    "warm": (255, 170, 80), "cool white": (200, 220, 255), "cool": (200, 220, 255), "yellow": (255, 210, 0),
    "orange": (255, 90, 0), "pink": (255, 40, 120), "hot pink": (255, 0, 90), "purple": (150, 0, 255), "violet": (120, 0, 255),
    "cyan": (0, 255, 255), "teal": (0, 200, 160), "magenta": (255, 0, 255), "lime": (140, 255, 0), "gold": (255, 160, 0),
    "turquoise": (0, 230, 200), "lavender": (170, 120, 255), "peach": (255, 120, 60), "sky blue": (60, 160, 255),
    "light blue": (90, 170, 255), "crimson": (220, 10, 40), "maroon": (120, 0, 20), "navy": (0, 0, 140), "mint": (80, 255, 160),
    "amber": (255, 120, 0), "coral": (255, 70, 60), "salmon": (255, 100, 80), "indigo": (60, 0, 200), "lilac": (190, 110, 255),
    "rose": (255, 30, 90), "emerald": (0, 220, 90), "aqua": (0, 255, 200), "scarlet": (255, 20, 0), "olive": (130, 150, 0),
    "ice blue": (140, 210, 255), "royal blue": (20, 40, 255), "blood red": (200, 0, 0), "neon green": (40, 255, 20),
    "neon pink": (255, 20, 180), "electric blue": (0, 110, 255),
}
# scenes: hues=(from, to) degrees on the colour wheel = the slow drift held inside that range; rgb = one fixed colour. level = brightness %.
SCENES = {
    "sunset": {"hues": (335, 42), "level": 90}, "sunrise": {"hues": (350, 55), "level": 70},
    "ocean": {"hues": (170, 225), "level": 90}, "forest": {"hues": (85, 150), "level": 80},
    "fire": {"hues": (0, 32), "level": 100, "fade": 40}, "aurora": {"hues": (115, 285), "level": 90},
    "romantic": {"hues": (318, 360), "level": 55}, "galaxy": {"hues": (235, 320), "level": 80},
    "relax": {"hues": (8, 50), "level": 45}, "gaming": {"hues": (175, 320), "level": 100, "fade": 90},
    "candle": {"rgb": (255, 110, 30), "level": 35}, "sleep": {"rgb": (255, 90, 0), "level": 8},
    "focus": {"rgb": (210, 225, 255), "level": 100}, "reading": {"rgb": (255, 170, 80), "level": 80},
    "movie": {"rgb": (255, 100, 30), "level": 15},
}
SCENE_WORDS = {
    "sunset": "sunset", "dusk": "sunset", "sunrise": "sunrise", "dawn": "sunrise",
    "ocean": "ocean", "sea": "ocean", "underwater": "ocean", "beach": "ocean", "forest": "forest", "jungle": "forest",
    "nature": "forest", "fire": "fire", "fireplace": "fire", "campfire": "fire", "lava": "fire", "aurora": "aurora",
    "northern lights": "aurora", "romantic": "romantic", "romance": "romantic", "date night": "romantic", "galaxy": "galaxy",
    "space": "galaxy", "relax": "relax", "relaxing": "relax", "calm": "relax", "chill": "relax", "cozy": "relax", "cosy": "relax",
    "gaming": "gaming", "game": "gaming", "candle": "candle", "candlelight": "candle", "sleep": "sleep", "bedtime": "sleep",
    "night light": "sleep", "focus": "focus", "work": "focus", "study": "focus", "studying": "focus", "reading": "reading",
    "movie": "movie", "cinema": "movie", "film": "movie",
}
_NUM_WORDS = {"ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
              "hundred": 100}

_lock = threading.RLock()
_io: asyncio.Lock | None = None
_loop: asyncio.AbstractEventLoop | None = None
_client = None
_idle_handle = None
_amb_task: asyncio.Task | None = None


# ---- state ----------------------------------------------------------------------------------------------------------------------

def _state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def _save(**kw) -> dict:
    with _lock:
        s = _state()
        s.update(kw)
        try:
            STATE.write_text(json.dumps(s))
        except OSError:
            log.exception("ledlamp: saving its state")
        return s


def _cfg(cfg, key: str, default=None):
    """Batsy's Config.get raises KeyError for a missing key."""
    try:
        return cfg.get(key)
    except (KeyError, TypeError):
        return default


def configured(cfg) -> bool:
    return bool(_cfg(cfg, "home.lamp"))


# ---- frames ---------------------------------------------------------------------------------------------------------------------

def frame(op: int, a: int = 0xFF, b: int = 0xFF, c: int = 0xFF, d: int = 0xFF) -> bytes:
    return bytes([0x7B, 0xFF, op, a & 255, b & 255, c & 255, d & 255, 0xFF, 0xBF])


def colour_frame(r: int, g: int, b: int) -> bytes:
    return frame(0x07, g, r, b, 0x00)  # (green, red, blue)


def scaled(rgb, level: int) -> tuple[int, int, int]:
    return tuple(max(0, min(255, round(v * level / 100))) for v in rgb)  # type: ignore[return-value]


def hsv_rgb(h: float, s: float = 1.0, v: float = 1.0) -> tuple[int, int, int]:
    r, g, b = colorsys.hsv_to_rgb((h % 360) / 360.0, s, v)
    return round(r * 255), round(g * 255), round(b * 255)


# ---- the Bluetooth link ---------------------------------------------------------------------------------------------------------

def _loop_thread() -> asyncio.AbstractEventLoop:
    global _loop
    with _lock:
        if _loop is None:
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, daemon=True, name="ledlamp-ble").start()
        return _loop


def _on_disconnect(_c) -> None:
    global _client
    _client = None


async def _release(address: str | None) -> None:
    """BlueZ can keep a dead connection to the lamp, and a connected lamp doesn't advertise: nobody (even we) can find it."""
    if not address:
        return
    try:
        p = await asyncio.create_subprocess_exec("bluetoothctl", "disconnect", address, stdout=asyncio.subprocess.DEVNULL,
                                                 stderr=asyncio.subprocess.DEVNULL)
        await asyncio.wait_for(p.wait(), 8)
    except Exception:
        return
    await asyncio.sleep(1.5)


async def _connect(address: str | None):
    """The fast way first (connect to the address BlueZ already knows: ~1 s); only when that fails let go of any stale link and scan."""
    from bleak import BleakClient, BleakScanner

    global _client
    if _client is not None and _client.is_connected:
        return _client
    if _client is not None:
        await _drop(release=True)
    if address:
        try:
            c = BleakClient(address, timeout=7, disconnected_callback=_on_disconnect)
            await c.connect()
            _client = c
            return c
        except Exception:
            pass
    await _release(address)
    dev = None
    if address:
        dev = await BleakScanner.find_device_by_address(address, timeout=8)
    if dev is None:
        dev = await BleakScanner.find_device_by_filter(lambda d, a: (d.name or a.local_name or "").startswith(NAME_PREFIX), timeout=8)
    if dev is None:
        raise OSError("the lamp isn't advertising: is it on, and is the LED Lamp app closed?")
    c = BleakClient(dev, timeout=20, disconnected_callback=_on_disconnect)
    await c.connect()
    _client = c
    _save(address=dev.address, name=dev.name)
    return c


async def _drop(release: bool = False) -> None:
    global _client, _idle_handle
    c, _client = _client, None
    _idle_handle = None
    if c is not None:
        try:
            await asyncio.wait_for(c.disconnect(), 6)
        except Exception:
            release = True
    if release:
        await _release(_state().get("address"))


def _drifting() -> bool:
    return _amb_task is not None and not _amb_task.done()


async def _write(address, frames: list[bytes], gap: float = 0.06) -> None:
    """One command at a time (two at once fought over the connection); the link stays up while the drift runs, else ~20 s."""
    global _idle_handle, _io
    if _io is None:
        _io = asyncio.Lock()
    async with _io:
        try:
            c = await _connect(address)
            for f in frames:
                await c.write_gatt_char(SERVICE_CHAR, f, response=False)
                if len(frames) > 1:
                    await asyncio.sleep(gap)
        except Exception:
            await _drop(release=True)
            raise
        if _idle_handle:
            _idle_handle.cancel()
            _idle_handle = None
        if not _drifting():
            _idle_handle = asyncio.get_running_loop().call_later(IDLE_DISCONNECT, lambda: asyncio.ensure_future(_drop()))


def _address(cfg):
    return _cfg(cfg, "home.lamp.address") or _state().get("address")


def _run(coro, timeout: float = 60):
    return asyncio.run_coroutine_threadsafe(coro, _loop_thread()).result(timeout=timeout)


def send(cfg, frames: list[bytes]) -> str | None:
    """-> None if it went out, else why not. One retry (a first connect can fail while the phone lets go)."""
    err = None
    for _ in range(2):
        try:
            _run(_write(_address(cfg), frames), 45)
            return None
        except Exception as e:  # noqa: BLE001
            err = str(e) or type(e).__name__
            log.info("ledlamp: %s", err)
    return err


# ---- the slow drift ---------------------------------------------------------------------------------------------------------------

def _walk_target(hue: float, lo: float, hi: float) -> float:
    """Where the drift heads next. Full wheel: 70-130 degrees on (mostly forward). A scene: somewhere else inside its hues."""
    if hi - lo >= 359:
        return hue + random.uniform(70, 130) * (1 if random.random() > 0.2 else -1)
    span = hi - lo
    for _ in range(12):
        t = random.uniform(lo, hi)
        if abs(t - hue) >= span * 0.3:
            return t
    return random.uniform(lo, hi)


async def _drift(address, first_ok: asyncio.Future) -> None:
    """Glide the hue forever while the state says ambient + on. Tiny steps twice a second, speed that never stops or jumps:
    the whole wheel = one constant-ish forward glide; a scene = a slow back-and-forth (eased, so no jerk at either end)."""
    first = True
    fails = 0
    last_save = 0.0
    last_rgb = None
    t0 = time.monotonic()
    s = _state()
    a, b = s.get("hues") or (0, 360)
    lo = float(a)
    hi = float(b) if float(b) > lo else float(b) + 360
    full = hi - lo >= 359
    hue = float(s.get("hue", random.uniform(lo, hi))) % 360
    phase = 0.0
    if not full:  # start where the saved hue is inside the range
        h = hue if lo <= hue <= hi else hue + 360
        x = min(1.0, max(0.0, (h - lo) / (hi - lo)))
        phase = __import__("math").acos(1 - 2 * x)
    prev = time.monotonic()
    while True:
        s = _state()
        if not (s.get("ambient") and s.get("on", True)):
            if not first_ok.done():
                first_ok.set_result(None)
            return
        now = time.monotonic()
        dt, prev = now - prev, now
        fade = max(15.0, float(s.get("fade") or DEFAULT_FADE))
        if full:
            deg_per_s = 100.0 / fade * (1 + 0.25 * __import__("math").sin((now - t0) / 41.0))  # (a gentle breathing of the speed)
            hue = (hue + deg_per_s * dt) % 360
        else:
            import math

            span = hi - lo
            phase += dt * math.pi / max(20.0, fade * span / 100.0)  # one trip across the range takes fade * span/100 s
            hue = (lo + span * (0.5 - 0.5 * math.cos(phase))) % 360
        rgb = scaled(hsv_rgb(hue, float(s.get("sat", 1.0)), 1.0), int(s.get("level", 100)))
        if rgb != last_rgb or first:
            try:
                await _write(address, ([frame(0x04, 1)] if first else []) + [colour_frame(*rgb)])
                last_rgb = rgb
                fails = 0
                if first and not first_ok.done():
                    first_ok.set_result(None)
                first = False
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                fails += 1
                if first and not first_ok.done():
                    first_ok.set_exception(e)
                    return
                log.info("ledlamp drift: %s (%d)", e, fails)
                await asyncio.sleep(min(60, 5 * fails))
                prev = time.monotonic()
                continue
        if time.time() - last_save > 30:
            last_save = time.time()
            _save(hue=hue, rgb=list(rgb))
        await asyncio.sleep(TICK)


async def _start_drift(address) -> None:
    global _amb_task
    await _stop_drift()
    fut = asyncio.get_running_loop().create_future()
    _amb_task = asyncio.ensure_future(_drift(address, fut))
    await asyncio.wait_for(fut, 50)


async def _stop_drift() -> None:
    global _amb_task
    t, _amb_task = _amb_task, None
    if t is not None and not t.done():
        t.cancel()
        try:
            await t
        except BaseException:  # noqa: BLE001
            pass


def _end_drift() -> None:
    _save(ambient=False)
    if _loop is not None:
        try:
            _run(_stop_drift(), 10)
        except Exception:  # noqa: BLE001
            pass


def ambient(cfg, hues=None, level=None, fade=None, name: str | None = None, keep: bool = False) -> str | None:
    """The default: the slow drift (over all colours, or a scene's range of hues). keep: a failure doesn't clear the wish (the resume retries)."""
    s = _state()
    _save(ambient=True, on=True, mode=0, static=False, scene=name, hues=list(hues) if hues else None,
          level=level if level else (s.get("level") or 100), fade=fade or (s.get("fade") if not name else None) or DEFAULT_FADE)
    try:
        _run(_start_drift(_address(cfg)), 60)
        return None
    except Exception as e:  # noqa: BLE001
        if not keep:
            _save(ambient=False)
        log.info("ledlamp: %s", e)
        return str(e) or type(e).__name__


def start(app) -> None:
    """Batsy just started: pick the drift up again if that is what the lamp was doing. If the lamp is busy (the phone app has it) keep
    trying every 30 s until it is free, or until you ask for something else."""
    if not configured(app.cfg):
        return

    def resume() -> None:
        s = _state()
        while s.get("ambient") and s.get("on"):
            if not ambient(app.cfg, s.get("hues"), s.get("level"), s.get("fade"), s.get("scene"), keep=True):
                return
            time.sleep(30)
            s = _state()

    threading.Thread(target=resume, daemon=True, name="ledlamp-resume").start()


def night_off(cfg) -> None:
    """Good night: the lamp goes dark and the drift stops."""
    if configured(cfg) and _state().get("on"):
        power(cfg, False)


# ---- the things you can ask of it ---------------------------------------------------------------------------------------------

def power(cfg, on: bool) -> str | None:
    if on:
        s = _state()
        if _cfg(cfg, "home.lamp.default") == "last":  # (config: default = "last" brings back the last steady colour or effect)
            if s.get("mode"):
                return set_effect(cfg, s["mode"])
            if s.get("static") and s.get("rgb"):
                return set_colour(cfg, tuple(s["rgb"]))
        return ambient(cfg, None, s.get("level"), s.get("fade"), None)  # the default: the slow drift over all the colours
    _end_drift()
    err = send(cfg, [frame(0x04, 0)])
    if not err:
        _save(on=False)
    return err


def set_colour(cfg, rgb, level: int | None = None) -> str | None:
    _end_drift()
    level = _state().get("level", 100) if level is None else level
    err = send(cfg, [frame(0x04, 1), colour_frame(*scaled(rgb, level))])
    if not err:
        _save(on=True, rgb=list(rgb), mode=0, level=level, static=True, scene=None, hues=None)
    return err


def set_effect(cfg, n: int) -> str | None:
    _end_drift()
    n = max(1, min(MAX_EFFECT, int(n)))
    err = send(cfg, [frame(0x04, 1), frame(0x03, n)])
    if not err:
        _save(on=True, mode=n, static=False, scene=None, hues=None)
    return err


def set_level(cfg, level: int) -> str | None:
    """Brightness 1..100 %: on the colour itself (the drift picks the new level up at its next step)."""
    level = max(1, min(100, int(level)))
    s = _state()
    _save(level=level)
    if s.get("ambient") and _drifting():
        return None
    if s.get("mode"):
        return "effects have no brightness control, only plain colours and the slow drift do"
    err = send(cfg, [frame(0x04, 1), colour_frame(*scaled(s.get("rgb") or (255, 255, 255), level))])
    if not err:
        _save(on=True)
    return err


def set_speed(cfg, level: int) -> None:
    """Speed 1..100 of the drift: 100 = a leg of the colour wheel in 30 s, ~74 = the default 3 minutes, 1 = ~10 minutes."""
    level = max(1, min(100, int(level)))
    _save(fade=30 + (100 - level) / 100 * 570)


def scene(cfg, name: str) -> str | None:
    sc = SCENES[name]
    if "rgb" in sc:
        err = set_colour(cfg, sc["rgb"], sc.get("level", 100))
        if not err:
            _save(scene=name)
        return err
    return ambient(cfg, sc["hues"], sc.get("level", 100), sc.get("fade"), name)


def status() -> dict:
    s = _state()
    fade = float(s.get("fade") or DEFAULT_FADE)
    return {"on": s.get("on"), "rgb": s.get("rgb"), "mode": s.get("mode", 0), "level": s.get("level", 100),
            "speed": round(100 - (fade - 30) / 5.7), "ambient": bool(s.get("ambient")), "scene": s.get("scene"),
            "scenes": list(SCENES), "max_effect": MAX_EFFECT}


def api(cfg, body: dict) -> dict:
    """The app buttons (web and phone): {"what": on|off|ambient|scene|colour|effect|level|speed, "value": ...} -> {"ok", "say", "lamp"}."""
    what, val = str(body.get("what", "")), body.get("value")
    if what in ("", "state"):
        return {"ok": True, "say": "", "lamp": status()}
    err = None
    try:
        if what in ("on", "off"):
            err = power(cfg, what == "on")
        elif what == "ambient":
            err = ambient(cfg, level=_state().get("level"))
        elif what == "scene":
            err = scene(cfg, str(val)) if str(val) in SCENES else "unknown scene"
        elif what == "colour":
            h = str(val or "").lstrip("#")
            err = set_colour(cfg, tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)))
        elif what == "effect":
            err = set_effect(cfg, int(val))
        elif what == "level":
            err = set_level(cfg, int(val))
        elif what == "speed":
            set_speed(cfg, int(val))
        else:
            return {"ok": False, "say": "Unknown."}
    except (ValueError, TypeError):
        return {"ok": False, "say": "That isn't a valid value."}
    return {"ok": not err, "say": f"The LED lamp didn't answer: {err}" if err else "Done.", "lamp": status()}


# ---- speech ---------------------------------------------------------------------------------------------------------------------

NAME = re.compile(r"\b(?:(?:neon|led|strip|rgb|mood|ambient|colou?r(?:ed)?|party|desk)\s+(?:light|lights|lamp|lamps|strip)|neon|the strip)\b")
_ASK = re.compile(r"^(?:is|are)\b.*\b(?:on|off)\b|\bstatus\b|\bwhat (?:colou?r|effect|mode)\b")
_AMBIENT = re.compile(r"\b(?:ambient|slow(?:ly)? (?:colou?rs?|colou?r change|fade|fading|transition\w*|drift\w*|cycle)|colou?r (?:cycle|drift|fade|shift|change)|"
                      r"cycle|drift|default|normal|usual|rainbow|go back|as before|auto(?:matic)?|resume)\b")


def _say(err: str | None, ok: str) -> str:
    return ok if not err else f"The LED lamp didn't answer: {err}"


def _tint(rgb, words: str):
    """Shade words in front of a colour: "dark teal", "pale pink", "deep blue", "bright orange"."""
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    if re.search(r"\b(?:dark|deep)\b", words):
        v *= 0.45
    if re.search(r"\b(?:light|pale|pastel|soft|baby)\b", words):
        s *= 0.5
    if re.search(r"\b(?:bright|vivid|neon|electric)\b", words):
        s, v = 1.0, 1.0
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return round(r * 255), round(g * 255), round(b * 255)


def _colour_in(n: str):
    for name in sorted(COLOURS, key=len, reverse=True):
        if re.search(rf"\b{name}\b", n):
            return name, _tint(COLOURS[name], n)
    return None, None


def _percent(rest: str) -> int | None:
    m = re.search(r"\b(\d{1,3})\s*(?:%|percent|per cent)", rest)
    if m:
        return int(m.group(1))
    for w, v in _NUM_WORDS.items():
        if re.search(rf"\b{w}\s*(?:percent|per cent|%)", rest):
            return v
    if re.search(r"\bhalf\b", rest):
        return 50
    return None


def handle(app, n: str) -> str | None:
    """"turn the neon light red", "led lamp sunset", "dim the led lamp to 30 percent", "make it slower": None if not about the lamp."""
    if not configured(app.cfg) or not NAME.search(n):
        return None
    cfg = app.cfg
    rest = NAME.sub(" ", n)
    st = _state()
    if _ASK.search(n):
        if st.get("on") is None:
            return "I haven't switched the lamp yet, so I don't know. It never tells me."
        if not st.get("on"):
            return "The LED lamp is off."
        what = (f"on the {st['scene']} scene" if st.get("scene") else "drifting slowly through the colours") if st.get("ambient") \
            else f"on effect {st['mode']}" if st.get("mode") else "on a steady colour"
        return f"The LED lamp is {what}, at {st.get('level', 100)} percent."
    m = re.search(r"\b(?:effect|mode|pattern|animation|show)\s*(?:number\s*)?(\d{1,3})\b", rest)
    if m:
        k = max(1, min(MAX_EFFECT, int(m.group(1))))
        return _say(set_effect(cfg, k), f"LED lamp, effect {k}.")
    if re.search(r"\b(?:next|another|different|change the) (?:effect|mode|pattern)\b|\bnext one\b", rest):
        k = (st.get("mode", 0) % MAX_EFFECT) + 1
        return _say(set_effect(cfg, k), f"Effect {k}.")
    if re.search(r"\b(?:previous|last|back) (?:effect|mode|pattern)\b", rest):
        k = max(1, (st.get("mode", 2) or 2) - 1)
        return _say(set_effect(cfg, k), f"Effect {k}.")
    if re.search(r"\b(?:random|surprise|disco|party)\b", rest) and not re.search(r"colou?r", rest):
        k = random.randint(1, 80)
        return _say(set_effect(cfg, k), f"Effect {k}.")
    if re.search(r"\brandom colou?r\b", rest):
        return _say(set_colour(cfg, hsv_rgb(random.uniform(0, 360))), "A random colour.")
    for word in sorted(SCENE_WORDS, key=len, reverse=True):  # moods and scenes
        if re.search(rf"\b{word}\b", rest) and not re.search(r"\b(?:minute|hour|alarm)\b", rest):
            name = SCENE_WORDS[word]
            return _say(scene(cfg, name), f"LED lamp, {name}.")
    if re.search(r"\b(?:faster|quicker|speed up|slower|slow down|more slowly|even slower)\b|\bspeed\b", rest):  # the drift's speed
        m = re.search(r"\bspeed\s*(?:to |at )?(\d{1,3})\b", rest)
        fade = float(st.get("fade") or DEFAULT_FADE)
        if m:
            lvl = int(m.group(1))
        elif re.search(r"faster|quicker|speed up", rest):
            lvl = round(100 - (max(15.0, fade / 1.8) - 30) / 5.7)
        else:
            lvl = round(100 - (min(600.0, fade * 1.8) - 30) / 5.7)
        set_speed(cfg, lvl)
        err = None if st.get("ambient") and st.get("on") else ambient(cfg, st.get("hues"), st.get("level"), _state().get("fade"), st.get("scene"))
        mins = float(_state().get("fade") or DEFAULT_FADE) * 3.6 / 60
        return _say(err, f"The colours now take about {mins:.0f} minutes to go all the way round.")
    pct = _percent(rest)
    if pct is not None or \
            re.search(r"\b(?:dim|dimmer|darker|brighter|full brightness|max brightness|lower|higher)\b", rest):
        cur = st.get("level", 100)
        if pct is not None:
            lvl = pct
        elif re.search(r"full|max", rest):
            lvl = 100
        elif re.search(r"\b(?:brighter|higher)\b", rest):
            lvl = min(100, cur + 25)
        else:
            lvl = max(5, cur - 25)
        return _say(set_level(cfg, lvl), f"LED lamp at {max(1, min(100, lvl))} percent.")
    if re.search(r"\b(?:warmer|cooler|colder)\b", rest):
        cur = st.get("rgb") or (255, 170, 80)
        h, s_, _v = colorsys.rgb_to_hsv(*(c / 255 for c in cur))
        h = (h * 360 + (-35 if "warmer" in rest else 35)) % 360 if s_ > 0.25 else 22 if "warmer" in rest else 215
        return _say(set_colour(cfg, hsv_rgb(h, max(s_, 0.35), 1.0)), "Warmer." if "warmer" in rest else "Cooler.")
    name, rgb = _colour_in(rest)
    if rgb:
        return _say(set_colour(cfg, rgb), f"LED lamp {name}.")
    if re.search(r"\b(?:off|out)\b|\bshut\b|\bturn off\b", rest):
        return _say(power(cfg, False), "LED lamp off.")
    if _AMBIENT.search(rest):
        return _say(ambient(cfg, level=st.get("level")), "LED lamp: slowly drifting through the colours.")
    if re.search(r"\bon\b|\bturn on\b|\bswitch on\b", rest):
        err = power(cfg, True)
        return _say(err, "LED lamp on, drifting slowly through the colours." if _state().get("ambient") else "LED lamp on.")
    return None
