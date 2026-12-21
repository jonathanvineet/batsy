"""Follow-ups from the company WhatsApp group: "@batsy remind Rehaan to finish the print files by 6 pm", "@batsy track this".

Batsy keeps the job, and when its time comes she texts the person in the group (tagging them). If they haven't written
anything in the group an hour after that, she phones them (the Android phone on the HP, phonecall.py) and asks for an
update. Nothing is said to the group about what they answered on the phone except that she called.

  wa_follow  one row per follow-up: who (phone), what, due (when she first texts), state
             waiting -> asked (texted, waiting an hour) -> replied | called | cancelled | done
  wa_seen    the last time each person wrote anything in the group (only the time, never the words)

Calls are only placed between 8 am and 10 pm; one at night waits for the morning.
"""
import logging
import threading
import re
import time

from batsy.shop import db, whatsapp

log = logging.getLogger("batsy.shop.followup")
WAIT = 3600          # s between the text and the call
CALL_FROM, CALL_TO = 8, 22
_started = False
_warned: dict = {}


def _tables() -> None:
    db.run("CREATE TABLE IF NOT EXISTS wa_follow (id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT, name TEXT, what TEXT, "
           "due REAL, state TEXT DEFAULT 'waiting', asked REAL, created REAL, created_by TEXT, grp TEXT DEFAULT '')")
    try:  # older tables: which group the ask came from (the text goes back to that group)
        db.run("ALTER TABLE wa_follow ADD COLUMN grp TEXT DEFAULT ''")
    except Exception:
        pass
    db.run("CREATE TABLE IF NOT EXISTS wa_seen (phone TEXT PRIMARY KEY, t REAL)")


def seen(phone: str) -> None:
    """Someone wrote in the group (not what): a follow-up waiting on them is answered."""
    _tables()
    p = whatsapp.digits(phone)
    db.run("INSERT OR REPLACE INTO wa_seen (phone, t) VALUES (?,?)", (p, time.time()))


def last_seen(phone: str) -> float:
    row = db.one("SELECT t FROM wa_seen WHERE phone = ?", (whatsapp.digits(phone),))
    return float(row["t"]) if row else 0.0


def brain() -> None:
    """The brain note 02 Projects/DreamForge/Team follow-ups.md, rewritten from the table (the table runs the timers; the
    note is the record Batsy and Jonathan can search, link and read in Obsidian). Tasks only: never the group's chat."""
    try:
        from batsy import vault

        if not vault.enabled():
            return
        rows = db.q("SELECT * FROM wa_follow ORDER BY id DESC LIMIT 80")
        mark = {"waiting": "texts " , "asked": "asked, waiting for a reply", "replied": "replied", "called": "called for an update",
                "done": "done", "cancelled": "cancelled"}

        def line(r):
            st = mark.get(r["state"], r["state"])
            when = f"{st}{when_text(r['due'])}" if r["state"] == "waiting" else st
            return (f"- {'[ ]' if r['state'] in ('waiting', 'asked') else '[x]'} **{r['name']}**: {r['what']} ({when}; set by "
                    f"{r['created_by']} {time.strftime('%d %b', time.localtime(r['created'] or time.time()))})")

        opened = [line(r) for r in rows if r["state"] in ("waiting", "asked")]
        closed = [line(r) for r in rows if r["state"] not in ("waiting", "asked")]
        text = (vault.frontmatter(type="followups", source="whatsapp group") + "\n# Team follow-ups\n\n"
                "What Batsy is chasing in the DreamForge group: she texts the person, and phones them an hour later if they stay "
                "silent. Kept up to date by Batsy.\n\n## Open\n" + ("\n".join(opened) or "- nothing") +
                "\n\n## Closed\n" + ("\n".join(closed) or "- nothing yet") + "\n")
        vault.submit(vault.write, vault.path("projects") / "DreamForge" / "Team follow-ups.md", text)
    except Exception:
        log.exception("follow-up brain note")


def person(ref: str) -> dict | None:
    """'Rehaan', 'rehaan anna', '919498355027' -> the group person."""
    ref = (ref or "").strip().lower()
    if not ref:
        return None
    ds = whatsapp.digits(ref) if any(c.isdigit() for c in ref) else ""
    for p in whatsapp.people():
        if (ds and p["phone"] == ds) or p["name"].lower() == ref or p["name"].lower() in ref.split() or ref in p["name"].lower():
            return p
    return None


def minutes_until(at: str) -> float:
    """'8pm', '8:30 pm', '20:00' -> minutes from now (tomorrow if that time has passed today). 0 = not a clock time."""
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*([ap])?\.?m?\b", (at or "").lower())
    if not m:
        return 0
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "p" and h < 12:
        h += 12
    elif ap == "a" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return 0
    now = time.time()
    t = time.localtime(now)
    due = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, h, mi, 0, 0, 0, -1))
    if due <= now:
        due += 86400
    return (due - now) / 60


def add(who: dict, what: str, minutes: float, by: str, grp: str = "", explicit: bool = False) -> dict:
    _tables()
    now = time.time()
    due = now + max(float(minutes or 60), 1) * 60
    words = lambda t: {w for w in re.findall(r"[a-z0-9]+", (t or "").lower()) if len(w) > 3}
    mine = words(what)
    for f in open_items():  # the same ask said again (a thank-you, a rephrase) is the same reminder, not a second one
        if f["phone"] == who["phone"] and now - (f["created"] or 0) < 6 * 3600 and mine and \
                len(mine & words(f["what"])) >= max(2, len(mine) // 2):
            if explicit:  # the same task with a new time ("text me at 8pm"): the time moves, it is not ignored
                db.run("UPDATE wa_follow SET due = ?, state = 'waiting', asked = NULL, grp = ? WHERE id = ?", (due, grp, f["id"]))
                brain()
                return {"id": f["id"], "name": who["name"], "what": f["what"], "due": due, "again": True}
            return {"id": f["id"], "name": who["name"], "what": f["what"], "due": f["due"], "again": True}
    fid = db.insert("wa_follow", phone=who["phone"], name=who["name"], what=(what or "the work").strip()[:300], due=due,
                    state="waiting", created=now, created_by=by, grp=grp)
    brain()
    return {"id": fid, "name": who["name"], "what": what, "due": due}


def open_items() -> list[dict]:
    _tables()
    return db.q("SELECT * FROM wa_follow WHERE state IN ('waiting','asked') ORDER BY due")


def finish(ref: str, state: str = "done") -> int:
    """Close the open follow-ups of a person (or all with an empty ref)."""
    n = 0
    p = person(ref) if ref else None
    for f in open_items():
        if not ref or (p and f["phone"] == p["phone"]):
            db.run("UPDATE wa_follow SET state = ? WHERE id = ?", (state, f["id"]))
            n += 1
    brain()
    return n


def when_text(ts: float) -> str:
    t = time.localtime(ts)
    today = time.localtime()
    s = time.strftime("%-I:%M %p", t).replace(":00", "")
    return s if t.tm_yday == today.tm_yday else s + time.strftime(" on %A", t)


def _calling_hours(now: float) -> bool:
    return CALL_FROM <= time.localtime(now).tm_hour < CALL_TO


def _tick(app) -> None:
    now = time.time()
    snap = lambda: [(r["id"], r["state"]) for r in db.q("SELECT id, state FROM wa_follow")]
    before = snap()
    try:
        _tick_inner(app, now)
    finally:
        if snap() != before:  # something moved: the brain note follows
            brain()


def _moot(f: dict) -> bool:
    """A follow-up about an order's file or confirmation is dropped once that order is no longer a quote (it was confirmed, or is
    printing, delivered or cancelled): nobody should be chased, or phoned, for something already done."""
    m = re.search(r"\bPD-\d{4}-\d{3}\b", f["what"] or "", re.I)
    if not m:
        return False
    o = db.one("SELECT status FROM orders WHERE upper(code) = ?", (m.group(0).upper(),))
    return bool(o) and o["status"] != "quote"


def _tick_inner(app, now: float) -> None:
    for f in open_items():
        if _moot(f):
            db.run("UPDATE wa_follow SET state = 'done' WHERE id = ?", (f["id"],))
            log.info("follow-up: dropped, its order has moved on: %s", f["what"])
            brain()
            continue
        if f["state"] == "waiting" and now >= f["due"]:
            text = f"Update on: {f['what']}. Reply here when you can."
            if whatsapp.say(app, text, mention=f["phone"], group=f.get("grp") or ""):
                db.run("UPDATE wa_follow SET state = 'asked', asked = ? WHERE id = ?", (now, f["id"]))
                log.info("follow-up: asked %s about %s", f["name"], f["what"])
            elif now - _warned.get(f["id"], 0) > 900:  # never fail silently: she couldn't post, and says so
                _warned[f["id"]] = now
                log.warning("follow-up: couldn't post to the group for %s (is shop.whatsapp_notify set, and n8n up?)", f["name"])
                try:
                    app.announce(f"I couldn't text {f['name']} in the group about {f['what']}. I'll keep trying.", kind="followup", force=True)
                except Exception:
                    log.exception("follow-up announce")
        elif f["state"] == "asked":
            if last_seen(f["phone"]) > (f["asked"] or 0):
                db.run("UPDATE wa_follow SET state = 'replied' WHERE id = ?", (f["id"],))
                log.info("follow-up: %s wrote back", f["name"])
            elif now - (f["asked"] or now) >= WAIT and _calling_hours(now):
                _call(app, f)


def _call(app, f: dict) -> None:
    from batsy import phonecall, phonewatch

    if not phonewatch.attached():
        db.run("UPDATE wa_follow SET asked = ? WHERE id = ?", (time.time() - WAIT + 900, f["id"]))  # try again in 15 min
        try:
            app.announce(f"I couldn't call {f['name']} for the update on {f['what']}: the phone isn't connected. I'll try again.",
                         kind="followup", force=True)
        except Exception:
            log.exception("follow-up announce")
        return
    db.run("UPDATE wa_follow SET state = 'called' WHERE id = ?", (f["id"],))
    whatsapp.say(app, "No reply in an hour, so I'm calling.", mention=f["phone"], group=f.get("grp") or "")
    purpose = (f"ask for an update on: {f['what']}. They were asked in the company WhatsApp group an hour ago and haven't "
               "answered. Ask how it's going and when it will be done, then say thanks and end the call.")
    log.info("follow-up: calling %s about %s", f["name"], f["what"])
    threading.Thread(target=phonecall.call, args=(app, phonecall._dialable("+" + whatsapp.digits(f["phone"])), f["name"], purpose), daemon=True,
                     name="followup-call").start()


def start(app) -> None:
    global _started
    if _started:
        return
    _started = True
    _tables()
    brain()

    def loop():
        while True:
            time.sleep(30)
            try:
                _tick(app)
            except Exception:
                log.exception("follow-up tick")

    threading.Thread(target=loop, daemon=True, name="wa-followup").start()
    log.info("follow-ups: watching the group's reminders")
