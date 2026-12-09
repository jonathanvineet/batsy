"""Batsy speaks up when something is worth it, and otherwise stays out of the way.

A Jarvis tells you before you have to ask: the deadline that's three days off, the call it's about to make for you, the
order that's been sitting ready for a day. Every nudge fires once, only when you're here and it's a sensible hour, never
while it's talking to you, never in night mode, and never more than one per 40 minutes (the most urgent first).

  start(app)    a thread: every 5 minutes, the nudges that are due
  due(app)      [(key, urgency, text)] right now (for the briefing and the tests)
"""
import datetime as dt
import json
import logging
import threading
import time

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.nudges")
FILE = DATA_DIR / "nudges.json"
GAP = 40 * 60            # s between two nudges
DEADLINE_STEPS = [(6 * 3600, "in a few hours"), (24 * 3600, "tomorrow"), (3 * 86400, "in three days"), (7 * 86400, "in a week")]


def _seen() -> dict:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}


def _mark(key: str) -> None:
    s = _seen()
    s[key] = time.time()
    FILE.write_text(json.dumps({k: v for k, v in s.items() if time.time() - v < 30 * 86400}))


def due(app) -> list[tuple[str, int, str]]:
    from batsy import mail, phonecall, tracker

    out, seen, now = [], _seen(), time.time()
    for t in tracker.active():  # deadlines, each step once (a week, three days, a day, hours)
        if t.get("kind") == "project":
            continue
        s = tracker.status(t)
        if not s.get("round") or s.get("left_s") is None or s["left_s"] <= 0:
            continue
        left = s["left_s"]
        for secs, label in DEADLINE_STEPS:
            if left <= secs:
                key = f"deadline:{t['id']}:{s['round']['when']}:{secs}"
                if key not in seen and not any(f"deadline:{t['id']}:{s['round']['when']}:{b}" in seen for b, _ in DEADLINE_STEPS if b <= secs):
                    out.append((key, 3 if secs <= 86400 else 2,
                                f"Heads-up: the {t['name']} {s['round']['what'][:1].lower() + s['round']['what'][1:]} is {label}, "
                                f"{mail._when(s['round']['when'])}."))
                break
    for c in phonecall._scheduled():  # the call it's about to make for him
        mins = (c["t"] - now) / 60
        key = f"call:{c['t']}"
        if 5 <= mins <= 12 and key not in seen:
            out.append((key, 3, f"I'm calling {c['name'] or c['num']} in about {round(mins)} minutes: {c['purpose'][:90]}. "
                                "Say cancel the call if you'd rather not."))
    try:  # printed and waiting to be handed over for a day or more
        from batsy.shop import db

        for o in db.q("SELECT o.id, o.title, o.updated, c.name AS cust FROM orders o LEFT JOIN customers c ON c.id = o.customer_id "
                      "WHERE o.status = 'ready'"):
            days = int((now - (o["updated"] or now)) // 86400)
            key = f"ready:{o['id']}:{days}"
            if days >= 1 and key not in seen:
                out.append((key, 1, f"{o['title'].replace(' turned', '')}" + (f" for {o['cust']}" if o["cust"] else "")
                            + f" has been ready to deliver for {days} day{'s' if days > 1 else ''}."))
    except Exception:
        pass
    return sorted(out, key=lambda x: -x[1])


def _ok_now(app) -> bool:
    h = dt.datetime.now().hour
    if h >= 23 or h < 7:
        return False
    ck = getattr(app, "cockpit", None)
    if ck is not None and getattr(ck, "night", False):
        return False
    pr = getattr(app, "presence", None)
    if pr is not None and getattr(pr, "is_alive", lambda: False)() and not getattr(pr, "here", True):
        return False  # away: it waits (the welcome back carries the important ones)
    try:
        return not app.busy()
    except Exception:
        return True


def tick(app) -> None:
    if not _ok_now(app) or time.time() - _seen().get("_last", 0) < GAP:
        return
    items = due(app)
    if not items:
        return
    key, _, text = items[0]
    _mark(key)
    _mark("_last")
    for k, _, _ in items[1:]:
        if k.startswith("ready:"):
            _mark(k)  # (the small ones aren't saved up and said back to back)
    log.info("nudge: %s", text)
    app.announce(text)


def start(app) -> None:
    def loop():
        time.sleep(90)
        while True:
            try:
                tick(app)
            except Exception:
                log.exception("nudges")
            time.sleep(300)

    threading.Thread(target=loop, daemon=True, name="nudges").start()
