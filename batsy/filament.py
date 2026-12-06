"""Filament spools: what you have, what's in the printer, how much is left, and buying more before it runs out.

  add("white", 2)          new spools (1 kg PLA unless said otherwise)
  load("black")            this colour is in the printer now (the open spool of it, else a new one)
  used(grams)              a print took this much (printer3d.stream_ended, from the G-code up to where it stopped)
  enough(grams)            before a print: a warning if the loaded spool won't last
  status()                 for the cockpit and the phone: the spools, the loaded one, levels

Low (150 g left by default): said once, and "Buy <colour> PLA filament" goes under the clock.
Voice: "I bought 2 white and 1 black filament", "switch to the black filament", "I loaded the white spool",
"how much filament is left", "the white spool is empty", "the black spool has about 300 grams left".
Kept in filament.json.
"""
import datetime as dt
import json
import logging
import re
import threading
import time

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.filament")
FILE = DATA_DIR / "filament.json"
LOW_G = 150
_lock = threading.Lock()
COLOURS = {"white": "#f2f2f2", "black": "#7a7a80",  # black shown grey: it has to show up on a dark screen "grey": "#8a8f98", "gray": "#8a8f98", "silver": "#c0c4cc",
           "red": "#e0453a", "blue": "#3a7be0", "green": "#3ab36b", "yellow": "#f5c518", "orange": "#ff8a3d",
           "purple": "#9b5de5", "pink": "#ff6fb1", "brown": "#8b5a2b", "gold": "#d4a72c", "clear": "#cfe8ff",
           "transparent": "#cfe8ff", "wood": "#b07b4f", "skin": "#e9b38a", "beige": "#e8d8b8"}
MATERIALS = r"pla\+?|pla plus|petg|abs|tpu|asa|silk pla|matte pla"
NUMS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "1": 1, "2": 2, "3": 3, "4": 4,
        "5": 5, "6": 6}


def _load() -> dict:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {"spools": [], "low_g": LOW_G}


def _save(d: dict) -> None:
    FILE.write_text(json.dumps(d, indent=1))


def _colour(text: str) -> str | None:
    return next((c for c in COLOURS if re.search(rf"\b{c}\b", text)), None)


def add(colour: str, n: int = 1, material: str = "PLA", grams: int = 1000, brand: str = "") -> list[dict]:
    with _lock:
        d = _load()
        first = max([x["id"] for x in d.get("spools", [])] + [0]) + 1  # unique even when added in the same instant
        new = [{"id": first + i, "colour": colour, "material": material.upper().replace("PLUS", "+"),
                "brand": brand, "total_g": grams, "left_g": grams, "added": dt.date.today().isoformat(),
                "loaded": False, "empty": False} for i in range(n)]
        d["spools"] = [*d.get("spools", []), *new]
        _save(d)
    return new


def spools(include_empty: bool = False) -> list[dict]:
    return [s for s in _load().get("spools", []) if include_empty or not s.get("empty")]


def loaded() -> dict | None:
    return next((s for s in spools() if s.get("loaded")), None)


def load(colour: str | None = None, spool_id: int | None = None) -> dict | None:
    """This one is in the printer now. A colour picks its open spool (the least left), else a new one."""
    with _lock:
        d = _load()
        live = [s for s in d["spools"] if not s.get("empty")]
        if spool_id is not None:
            pick = next((s for s in live if s["id"] == spool_id), None)
        else:
            same = [s for s in live if s["colour"] == colour]
            opened = [s for s in same if s["left_g"] < s["total_g"]]
            pick = min(opened, key=lambda s: s["left_g"]) if opened else (same[0] if same else None)
        if not pick:
            return None
        for s in d["spools"]:
            s["loaded"] = s["id"] == pick["id"]
        _save(d)
        return pick


def used(grams: float, job: str = "", say=None) -> None:
    """A print (or part of one) took this much off the loaded spool."""
    if not grams or grams <= 0:
        return
    with _lock:
        d = _load()
        s = next((x for x in d["spools"] if x.get("loaded") and not x.get("empty")), None)
        if not s:
            return
        s["left_g"] = max(0, round(s["left_g"] - grams, 1))
        s.setdefault("opened", dt.date.today().isoformat())
        _save(d)
        log.info("filament: %s %s -%.1f g (%s) -> %.0f g left", s["colour"], s["material"], grams, job, s["left_g"])
    _check_low(s, say)


def _check_low(s: dict, say=None) -> None:
    """Running low: once per spool, say so and put "buy more" under the clock (unless another full one is waiting)."""
    d = _load()
    low = d.get("low_g", LOW_G)
    if s["left_g"] > low or s.get("warned_low"):
        return
    spare = [x for x in spools() if x["colour"] == s["colour"] and x["id"] != s["id"] and x["left_g"] > low]
    with _lock:
        d = _load()
        for x in d["spools"]:
            if x["id"] == s["id"]:
                x["warned_low"] = True
        _save(d)
    msg = f"The {s['colour']} {s['material']} spool is down to {round(s['left_g'])} grams."
    if spare:
        msg += f" You have {len(spare)} more {s['colour']} spool{'s' if len(spare) > 1 else ''} ready."
    else:
        from batsy.memory_store import get_store

        get_store().add_agenda(dt.date.today().isoformat(), f"Buy {s['colour']} {s['material']} filament")
        msg += f" It's your last {s['colour']} one, so I've put buying more under the clock."
    (say or log.info)(msg)


def enough(grams: float) -> str:
    """Before a print: "" if fine, else a warning to say with the "is the bed clear?" question."""
    s = loaded()
    if not s or not grams:
        return ""
    if grams > s["left_g"]:
        return (f" Careful: it needs {round(grams)} grams and the {s['colour']} spool has about {round(s['left_g'])} left,"
                f" so it would run out part way.")
    return ""


def status(printing_g: float = 0) -> dict:
    """printing_g: what the print running now has used so far; the loaded spool shows that already gone (live)."""
    live = [dict(x) for x in spools()]
    for x in live:
        if x.get("loaded") and printing_g:
            x["left_g"] = max(0, round(x["left_g"] - printing_g, 1))
    by = {}
    for s in live:
        by.setdefault(f"{s['colour']} {s['material']}", []).append(s)
    return {"loaded": next((x for x in live if x.get("loaded")), None), "low_g": _load().get("low_g", LOW_G),
            "spools": [{**s, "hex": COLOURS.get(s["colour"], "#999"), "pct": round(100 * s["left_g"] / (s["total_g"] or 1))}
                       for s in sorted(live, key=lambda s: (not s.get("loaded"), s["colour"], s["left_g"]))],
            "totals": {k: round(sum(x["left_g"] for x in v)) for k, v in by.items()}}


def _say_left() -> str:
    live = spools()
    if not live:
        return "I don't have any spools on the list. Say I bought, and what colours."
    lo = loaded()
    bits = []
    if lo:
        bits.append(f"In the printer: {lo['colour']} {lo['material']}, about {round(lo['left_g'])} grams left.")
    rest = {}
    for s in live:
        if s is not lo and not (lo and s["id"] == lo["id"]):
            rest.setdefault(s["colour"], []).append(s)
    for c, ss in rest.items():
        full = [s for s in ss if s["left_g"] >= s["total_g"]]
        bits.append(f"{len(ss)} {c} spool{'s' if len(ss) > 1 else ''}" + (" unopened" if len(full) == len(ss) else
                                                                           f", {round(sum(s['left_g'] for s in ss))} grams in all") + ".")
    return " ".join(bits)


ENOUGH = re.compile(r"\benough\b|\bwill (?:it|the \w+(?: spool)?) (?:last|run out)\b|\brun out\b|\bhow many more\b")


def _need(app, n: str) -> tuple[float, str]:
    """Grams a job needs: the slice of what's named ("another lithophane": its kind's newest slice), else the
    current slice."""
    names = {"lithophane": "litho", "litho": "litho", "flute": "flute", "stand": "stand", "keychain": "key"}
    key = next((v for k, v in names.items() if k in n), None)
    try:
        rows = app.hub.slices(40)  # the recently sliced list (newest first)
    except Exception:
        rows = []
    for r in rows:
        if key and key in r["name"].lower() and r.get("grams"):
            return float(r["grams"]), r["name"]
    last = (getattr(app, "slice_last", None) or {}).get("result") or {}
    return float(last.get("grams") or 0), last.get("name") or "the current slice"


def _enough(app, n: str) -> str:
    c = _colour(n)
    pool = [x for x in spools() if (not c or x["colour"] == c)]
    if not pool:
        return f"You don't have any {c or ''} spools on the list.".replace("  ", " ")
    need, what = _need(app, n)
    lo = next((x for x in pool if x.get("loaded")), None)
    have = lo["left_g"] if lo else max(x["left_g"] for x in pool)
    total = sum(x["left_g"] for x in pool)
    if not need:
        return f"You have {round(total)} grams of {c or 'filament'} in all, {round(have)} on the {'loaded' if lo else 'fullest'} spool."
    return ((f"Yes. {what} takes about {round(need)} grams and the {'loaded ' if lo else ''}{c or ''} spool has "
             f"{round(have)}, enough for about {int(have // need)} more." if have >= need else
             f"Not on that spool: {what} takes about {round(need)} grams and it has {round(have)}.")
            + (f" {round(total)} grams of {c} in all." if c and len(pool) > 1 else "")).replace("  ", " ")


BOUGHT = re.compile(rf"\b(?:i |we )?(?:bought|ordered|received|got (?:new|more|another|a|an|\d|two|three)|just got)\b.*?\b"
                    rf"(?:filament|spools?|rolls?|{MATERIALS})\b")  # ("do I have enough white" isn't buying any)
SWITCH = re.compile(r"\b(?:switch|change|swap|load|put|use|changed|switched|loaded|swapped|put in)\b.*?\b"
                    r"(?:filament|spool|roll|colou?r|pla|petg)\b|\b(?:print|printing) (?:with|in) (?:the )?\w+ "
                    r"(?:filament|pla)\b")
FEED = re.compile(r"^(?:please |can you |now )*(?:load|feed|purge|pull) (?:in )?(?:the )?(?:new )?(?:\w+ )?"
                  r"(?:filament|spool)(?: in)?\b")
LEFT = re.compile(r"\bhow much (?:\w+ )?(?:filament|pla|petg|spool)\b|\bfilament (?:left|status|level)\b|"
                  r"\bhow much is left on the \w+ spool\b")
EMPTY = re.compile(r"\b(?:the )?(?P<c>\w+) (?:spool|filament|roll) (?:is|has) (?:empty|finished|done|out|run out|over)\b|"
                   r"\b(?:ran|run) out of (?P<c2>\w+) (?:filament|pla)\b")
SET = re.compile(r"\b(?:the )?(?P<c>\w+) (?:spool|roll) has (?:about |around |roughly )?(?P<g>\d+) ?(?:g|grams)\b")


def handle(app, n: str) -> str | None:
    if not re.search(r"filament|spool|\broll\b|\bpla\b|petg|\bpurg|\bold colou?r", n):
        return None
    m = SET.search(n)
    if m and _colour(m.group("c")):
        c, g = _colour(m.group("c")), float(m.group("g"))
        s = (loaded() if loaded() and loaded()["colour"] == c else None) or next((x for x in spools() if x["colour"] == c), None)
        if not s:
            return f"I don't have a {c} spool on the list."
        with _lock:
            d = _load()
            for x in d["spools"]:
                if x["id"] == s["id"]:
                    x["left_g"], x["warned_low"] = g, False
            _save(d)
        return f"Okay, the {c} spool has {round(g)} grams."
    m = EMPTY.search(n)
    if m and _colour(m.group("c") or m.group("c2") or ""):
        c = _colour(m.group("c") or m.group("c2"))
        s = (loaded() if loaded() and loaded()["colour"] == c else None) or next((x for x in spools() if x["colour"] == c), None)
        if not s:
            return f"I don't have a {c} spool on the list."
        with _lock:
            d = _load()
            for x in d["spools"]:
                if x["id"] == s["id"]:
                    x.update(empty=True, loaded=False, left_g=0)
            _save(d)
        spare = [x for x in spools() if x["colour"] == c]
        if spare:
            return f"Marked it empty. You have {len(spare)} more {c} spool{'s' if len(spare) > 1 else ''}; say I loaded the {c} spool when it's in."
        from batsy.memory_store import get_store

        get_store().add_agenda(dt.date.today().isoformat(), f"Buy {c} {s['material']} filament")
        return f"Marked it empty. That was your last {c} spool, so buying more is under the clock."
    if ENOUGH.search(n):  # "do I have enough white for another lithophane": the grams, worked out
        return _enough(app, n)
    if LEFT.search(n):
        return _say_left()
    if BOUGHT.search(n) and not SWITCH.search(n):
        got = re.findall(rf"\b(a|an|one|two|three|four|five|six|\d)\s+({'|'.join(COLOURS)})\b", n)
        if not got and _colour(n):
            got = [("1", _colour(n))]
        if not got:
            return "Which colours, and how many of each?"
        mat = (re.search(rf"\b({MATERIALS})\b", n) or [None, "PLA"])[1]
        g = re.search(r"\b(\d{3,4}) ?(?:g|grams)\b|\b(\d(?:\.\d)?) ?kg\b", n)
        grams = int(g.group(1)) if g and g.group(1) else int(float(g.group(2)) * 1000) if g else 1000
        for num, c in got:
            add(c, NUMS.get(num, 1), mat, grams)
        said = " and ".join(f"{NUMS.get(num, 1)} {c}" for num, c in got)
        return (f"Added {said} {mat.upper()} spool{'s' if sum(NUMS.get(x, 1) for x, _ in got) > 1 else ''}, "
                f"{grams} grams each." + ("" if loaded() else " Which one is in the printer? Say I loaded the white spool."))
    if FEED.search(n):  # "load the new filament": heat, pull it in, purge the old colour (the printer does it)
        c = _colour(n)
        s = load(c) if c else loaded()
        if c and not s:
            return f"You don't have a {c} spool on the list."
        pr = getattr(app, "printer3d", None)
        if pr is None:
            return "The printer isn't connected."
        if not app._confirm_now("Heat the nozzle and pull the new filament in? Keep the bed clear."):
            return "Okay, I won't."
        return pr.load_filament()
    if re.search(r"\bpurge (?:some )?more\b|\bmore purg|\bkeep purging\b|\bold colou?r\b.*\b(?:still|coming)\b|\bstill (?:the )?old colou?r\b", n):
        pr = getattr(app, "printer3d", None)
        return pr.load_filament(more=True) if pr else "The printer isn't connected."
    if re.search(r"\bstop (?:the )?(?:loading|purging|filament)\b", n):
        pr = getattr(app, "printer3d", None)
        return pr.stop_load() if pr else "The printer isn't connected."
    if SWITCH.search(n):
        c = _colour(n)
        if not c:
            return "Which colour?"
        s = load(c)
        if not s:
            return f"You don't have a {c} spool on the list. Say I bought a {c} spool first."
        pr = getattr(app, "printer3d", None)
        busy = pr is not None and (pr.state.get("printing") or pr.state.get("paused"))
        tip = "" if busy else (" To swap it: say heat the printer, pull the old filament out once the nozzle's hot, "
                               "and feed the new one in until it comes out of the nozzle.")
        return f"Okay, {c} {s['material']} is in the printer now, about {round(s['left_g'])} grams.{tip}"
    return None
