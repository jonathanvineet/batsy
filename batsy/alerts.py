"""Alerts worth hearing: Batsy.announce() asks here before it speaks, pushes or writes an alert into the conversation.

It was saying "the laptop is running hot at 90 ... 92 ... 95 ... 96 ... 97" a dozen times: each number made the sentence
"new". Now:
  * the same alert (digits ignored) is said once, then not again until a cooldown has passed, or it got worse;
  * quiet hours (23:00 - 07:00): only urgent alerts are spoken. The rest are kept (alerts_digest.jsonl) for the morning;
  * what was held back is counted, so "how many alerts did you hold back" has an answer.
Urgent = something is broken or someone needs you now (a failed print, a heater, a call, the disk).
"""
import json
import logging
import re
import threading
import time
from pathlib import Path

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.alerts")
DIGEST = DATA_DIR / "alerts_digest.jsonl"
URGENT = re.compile(r"print (?:has )?failed|print .*stopped|paused (?:the|your) print|heater|thermal|disconnected|can't reach the printer|"
                    r"incoming call|is calling|at the door|smoke|fire|disk .*(?:full|almost)|battery .*(?:critical|[1-5] ?percent)|"
                    r"not sure .*printer|printer .*(?:stalled|stuck|failing)", re.I)
HEAT = re.compile(r"running hot at (\d+)", re.I)
COOLDOWN = {"hot": 45 * 60, "default": 10 * 60}
QUIET = (23, 7)
_lock = threading.Lock()
_last: dict[str, dict] = {}
stats = {"spoken": 0, "held": 0, "night": 0}


def _key(text: str) -> str:
    return re.sub(r"\d+(?:\.\d+)?", "#", text.lower()).strip(" .!")[:90]


def quiet_now(now: float | None = None) -> bool:
    h = time.localtime(now or time.time()).tm_hour
    return h >= QUIET[0] or h < QUIET[1]


def urgent(text: str) -> bool:
    return bool(URGENT.search(text))


def gate(text: str, kind: str = "", force: bool = False, now: float | None = None) -> dict:
    """{"drop": bool, "voice": bool, "why": str}: drop = say and show nothing (a repeat); voice = may speak (else only shown)."""
    now = now or time.time()
    key = _key(text)
    heat = HEAT.search(text)
    hot = int(heat.group(1)) if heat else None
    with _lock:
        prev = _last.get(key)
        cool = COOLDOWN["hot" if heat else "default"]
        if prev and not force and now - prev["t"] < cool:
            worse = hot is not None and prev.get("hot") is not None and hot >= prev["hot"] + 5
            if not worse and not (hot is not None and hot >= 100):
                stats["held"] += 1
                _digest(text, "repeat")
                return {"drop": True, "voice": False, "why": "said a moment ago"}
        _last[key] = {"t": now, "hot": hot}
        if len(_last) > 200:
            for k in sorted(_last, key=lambda k: _last[k]["t"])[:100]:
                _last.pop(k, None)
    if not force and quiet_now(now) and not urgent(text):
        stats["night"] += 1
        _digest(text, "night")
        return {"drop": False, "voice": False, "why": "quiet hours"}
    stats["spoken"] += 1
    return {"drop": False, "voice": True, "why": ""}


def _digest(text: str, why: str) -> None:
    try:
        with open(DIGEST, "a") as f:
            f.write(json.dumps({"t": int(time.time()), "why": why, "text": text[:200]}) + "\n")
    except OSError:
        pass


def held_since(t: float) -> list[dict]:
    out = []
    try:
        for line in DIGEST.read_text().splitlines()[-400:]:
            r = json.loads(line)
            if r["t"] >= t and r["why"] == "night":
                out.append(r)
    except (OSError, ValueError):
        pass
    return out
