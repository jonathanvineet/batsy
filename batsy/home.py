"""The room's light is the neon LED lamp (batsy/ledlamp.py, Bluetooth). Plain light words go to it, instantly, no AI:
"turn on the light", "lights off", "night mode" (the lamp on, dim and warm), "is the light on?", two claps (flip it).

Good night: routines.night() asks off_after_conversation(): the lamp goes off only once the whole good-night talk is
over (Batsy done speaking, nothing said or shown for a few seconds), never in the middle of it.
"""
import re
import logging
import threading
import time

THING = r"(?:the |my |room |bedroom |)(?:light|lights|lamp|room light|bedroom light)"
ASK = re.compile(rf"^(?:is|are) {THING} (?:on|off)|{THING} status|(?:is|are) {THING} on or off$")
TOGGLE = re.compile(rf"^(?:please )?(?:toggle|flip|switch) {THING}$")


log = logging.getLogger("batsy.home")


def _lamp(app):
    from batsy import ledlamp

    return ledlamp if ledlamp.configured(app.cfg) else None


def lamp_on(app) -> bool | None:
    """What Batsy last told the lamp (it never answers): True / False, None if no lamp or never switched."""
    ll = _lamp(app)
    return None if ll is None else ll._state().get("on")


def set_lamp(app, on: bool, night: bool = False) -> str | None:
    """On / off (night: on, dim and warm). None when it worked, else what went wrong."""
    ll = _lamp(app)
    if ll is None:
        return "No lamp is set up."
    if on and night:
        return ll.scene(app.cfg, "sleep")
    return ll.power(app.cfg, on)


# how speech recognition tends to write "night mode"
NIGHT_MODE = re.compile(r"\b(?:nice|nite|knight|night|nights|nyt) (?:mode|mood|moat|morals?|mo|mold|mod|modes|more)\b")


# A light command ANYWHERE in what was heard: speech comes out messy ("Kachi turn off the light. Turn off the
# light.", "Light offs.", "Lights of Batsy. Lights off."), so whole-sentence matching isn't enough.
_L = r"(?:light|lights|lamp|lamps)"
SPOTS = [
    (re.compile(rf"\b(?:turn|switch|put|flip|shut)\s+(?:the |my |that |this )?{_L}\s+(on|off|of|offs)\b"), 1),
    (re.compile(rf"\b(?:turn|switch|put|flip|shut)\s+(on|off)\s+(?:the |my |that |this )?{_L}\b"), 1),
    (re.compile(rf"\b{_L}\s+(on|off|offs|of)\b(?!\s+(?:the|a|my|this|that|your)\b)"), 1),
    (re.compile(r"\b(night mode)\b"), 1),
    (re.compile(r"\b(lights out)\b"), 1),
]
NOT = re.compile(r"\b(don'?t|do not|never|keep|leave|stop|without|didn'?t|doesn'?t|won'?t|why|how|when|should i|can i)\b")


def spot(n: str) -> bool | None:
    """True (on) / False (off) for the LAST light command in the sentence, None if there isn't one."""
    found = []
    for rx, g in SPOTS:
        for m in rx.finditer(n):
            word = m.group(g)
            before = n[max(0, m.start() - 25):m.start()]
            if NOT.search(before):  # "don't turn off the light", "keep the lights on"
                continue
            found.append((m.start(), word in ("on", "night mode")))
    return sorted(found)[-1][1] if found else None


def handle(app, n: str) -> str | None:
    if len(n.split()) <= 8:
        n = NIGHT_MODE.sub("night mode", n)
    if re.search(r"\bprinters?(?:'s)? (?:light|lamp)\b", n):
        return None  # the printer's own lamp (printer.py), not the room's
    ask, toggle = ASK.match(n), TOGGLE.match(n)
    want = None if (ask or toggle) else spot(n)
    if want is None and not (ask or toggle):
        return None
    if _lamp(app) is None:
        return "I don't have a lamp set up. Add it under [home.lamp] in the config."
    if ask:
        st = lamp_on(app)
        return "I haven't switched the lamp yet, so I don't know." if st is None else f"The lamp is {'on' if st else 'off'}."
    if toggle:
        want = not lamp_on(app)
    if want:
        app._lights_off_pending = None  # you want it on: cancel a pending good-night switch-off
    night = "night mode" in n and want
    err = set_lamp(app, bool(want), night=night)
    if err:
        return f"The lamp didn't take it: {err}"
    return "Night mode. Lamp on, dim." if night else f"Lamp {'on' if want else 'off'}."


_last_clap = 0.0


def clap(app) -> None:
    """Two claps (batsy/voice/clap.py): flip the lamp. Claps within 1.5 s of a flip are ignored."""
    global _last_clap
    if time.time() - _last_clap < 1.5 or _lamp(app) is None:
        return
    _last_clap = time.time()
    on = not lamp_on(app)
    log.info("clap: lamp %s", "on" if on else "off")
    threading.Thread(target=set_lamp, args=(app, on), daemon=True, name="clap-lamp").start()


def off_when_done_speaking(app) -> None:
    """The good-night talk just ended ("Sleep well."): lights off the moment Batsy finishes saying it."""
    started = time.time()
    app._lights_off_pending = started

    def wait() -> None:
        time.sleep(0.3)  # let the goodbye reach the speaker queue
        app.speaker.wait_idle(30)
        if getattr(app, "_lights_off_pending", None) != started:  # you turned it back on meanwhile
            return
        app._lights_off_pending = None
        try:
            from batsy import ledlamp

            ledlamp.night_off(app.cfg)  # the lamp goes dark, its colours stop drifting
        except Exception:
            log.exception("lamp off for the night")

    threading.Thread(target=wait, daemon=True, name="lights-off-now").start()


def off_after_conversation(app, quiet: float = 4, longest: float = 600) -> None:
    """Turn the lights off once the current conversation is really over: Batsy isn't waiting for an answer, isn't
    speaking, and nothing has been said or shown for `quiet` seconds. At most `longest` seconds from now."""
    started = time.time()
    app._lights_off_pending = started

    def wait() -> None:
        while time.time() - started < longest:
            time.sleep(2)
            if getattr(app, "_lights_off_pending", None) != started:  # superseded (e.g. "turn the light on")
                return
            busy = (app.routines.capturing or not app.speaker.idle()
                    or time.time() - max(app.overlay.last_active, getattr(app, "last_turn", 0)) < quiet)
            if not busy:
                break
        if getattr(app, "_lights_off_pending", None) != started:
            return
        app._lights_off_pending = None
        try:
            from batsy import ledlamp

            ledlamp.night_off(app.cfg)  # the lamp goes dark, its colours stop drifting
        except Exception:
            log.exception("lamp off for the night")

    threading.Thread(target=wait, daemon=True, name="lights-off-later").start()
