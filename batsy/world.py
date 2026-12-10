"""What Batsy knows right now, as facts with their ages: the one block every decision reads.

Built on context.py's parts (printer, filament, projects, deadlines, todo, parcels, files, mail) and adding what was
missing when Batsy guessed: the company (what's ready to deliver, who owes what), calls (scheduled, waiting to be
asked, the last one), presence (here, away since, night), the subject of the conversation (focus.py), and the open
loops (everything Batsy promised or must ask). Each part says how old its facts are, so nothing stale is read as now
("the Ratchet Bridge started ten hours ago, so it's likely finished").

  block(app, text, limit)   the facts for this request: always the clock, presence, focus and open loops; the rest
                            when the words call for it
  open_loops(app)           [str] everything promised or pending
"""
import datetime as dt
import json
import logging
import re
import time
from pathlib import Path

from batsy import context, focus
from batsy.config import DATA_DIR

log = logging.getLogger("batsy.world")
WANTS = {**context.WANTS,
         "company": r"company|order|orders|quote|price|deliver|delivered|ready|owed|paid|customer|profit|invoice|rehaan|karan|"
                    r"print job|clamp|wedge|probe",
         "calls": r"call|called|calls|phone|ring|rang|spoke|said|ask|tell|rehaan|karan|callback|missed",
         "presence": r"here|away|home|out|back|sleep|night|private|camera|watching",
         }


def _ago(t: float) -> str:
    return focus._ago(t)


def _company(app) -> list[str]:
    from batsy.shop import db, reports

    out = []
    rows = db.q("SELECT o.title, o.status, o.price, o.price_override, o.paid, c.name AS cust FROM orders o "
                "LEFT JOIN customers c ON c.id = o.customer_id WHERE o.status NOT IN ('cancelled') ORDER BY o.id")
    live = [r for r in rows if r["status"] != "delivered"]
    for status in ("ready", "printing", "confirmed", "quote"):
        sel = [r for r in live if r["status"] == status]
        if sel:
            label = {"ready": "Printed, ready to deliver", "printing": "Printing", "confirmed": "Confirmed, not printed",
                     "quote": "Quoted, not printed yet"}[status]
            out.append(f"Company, {label}: " + "; ".join(
                f"{r['title'].replace(' turned', '')}" + (f" for {r['cust']}" if r["cust"] else "")
                + f" ₹{round(r['price_override'] if r['price_override'] is not None else (r['price'] or 0))}" for r in sel) + ".")
    owed = [r for r in rows if r["status"] == "delivered" and (r["price_override"] or r["price"] or 0) > (r["paid"] or 0)]
    if owed:
        out.append("Delivered but unpaid: " + "; ".join(
            f"{r['title']} ({r['cust'] or '?'}) ₹{round((r['price_override'] or r['price'] or 0) - (r['paid'] or 0))}" for r in owed) + ".")
    try:
        p = reports.pnl(30)
        out.append(f"Company, last 30 days: revenue ₹{round(p['revenue'])}, profit ₹{round(p['profit'])}.")
    except Exception:
        pass
    return out


def _calls(app) -> list[str]:
    from batsy import phonecall

    out = []
    for c in phonecall._scheduled():
        out.append(f"Scheduled call: {c['name'] or c['num']} {phonecall._say_time(dt.datetime.fromtimestamp(c['t']))}"
                   f" ({c['purpose'][:90]}).")
    for f in phonecall._followups():
        out.append(f"Caller waiting for an answer: {f['name'] or f['num']} asked ({_ago(f['t'])}): {f['question'][:100]}")
    try:
        last = max((DATA_DIR / "calls").glob("*.json"), key=lambda p: p.stat().st_mtime)
        d = json.loads(last.read_text())
        out.append(f"Last call: {d.get('name') or d.get('number')}, {_ago(last.stat().st_mtime)}, "
                   f"{d.get('seconds', 0)} s. {(d.get('summary') or '')[:200]}")
    except (ValueError, OSError):
        pass
    return out


def _presence(app) -> list[str]:
    out = []
    pr = getattr(app, "presence", None)
    if pr is not None and getattr(pr, "is_alive", lambda: False)():
        from batsy import presence

        if presence.private():
            out.append("Camera: private mode (not watching).")
        elif getattr(pr, "here", False):
            out.append("Jonathan is here (the camera sees him).")
        else:
            out.append(f"Jonathan is away (not seen for {round((time.time() - getattr(pr, 'last_seen', time.time())) / 60)} min).")
    try:  # the Mac app: where he really works, and what's on its screen
        from batsy import macapi

        out += macapi.lines()
    except Exception as e:
        log.debug("mac: %s", e)
    ck = getattr(app, "cockpit", None)
    if ck is not None and getattr(ck, "night", False) and time.time() < getattr(ck, "asleep_until", 0):
        out.append("Night mode: he said good night; stay quiet until morning unless it's urgent.")
    return out


def open_loops(app) -> list[str]:
    """Everything Batsy promised or has waiting, in one list."""
    out = []
    try:
        from batsy import phonecall

        for c in phonecall._scheduled():
            out.append(f"call {c['name'] or c['num']} {phonecall._say_time(dt.datetime.fromtimestamp(c['t']))}: {c['purpose'][:80]}")
        for f in phonecall._followups():
            out.append(f"ask Jonathan for {f['name'] or 'a caller'}: {f['question'][:80]}")
    except Exception:
        pass
    pend = getattr(app, "pending_done", None)
    if pend and time.time() - pend.get("t", 0) < 900:
        out.append(f"ask whether he did: {pend.get('part', '')[:60]}")
    return out


def _focus(app) -> list[str]:
    b = focus.block(app)
    return [b] if b else []


PARTS = {**context.PARTS, "company": _company, "calls": _calls, "presence": _presence}


BRIEF = re.compile(r"\b(?:brief me|briefing|catch me up|what did i miss|what(?:'s| is) (?:up|new|going on|happening)|"
                   r"anything (?:new|i should know|important)|status report|update me|how are things|what do i have)\b", re.I)


def block(app, text: str, limit: int = 1500) -> str:
    """The facts for this request ('' never: the clock and the subject are always there). A briefing ("catch me up")
    gets every part, and a bigger block."""
    t = (text or "").lower()
    if BRIEF.search(t):
        t = " ".join(WANTS.keys()) + " " + t
        limit = max(limit, 2600)
    lines = [f"It's {dt.datetime.now():%A %d %B %Y, %I:%M %p} (India)."]
    lines += _presence(app)
    lines += _focus(app)
    try:
        from batsy import missed

        news = missed.pending()
        if news:
            lines.append("Not yet heard by him (said while he was away; mention it if relevant): "
                         + " | ".join(f"{x['text'][:200]}" for x in news[:3]))
    except Exception:
        pass
    loops = open_loops(app)
    if loops:
        lines.append("Open loops (you promised or are waiting): " + "; ".join(loops) + ".")
    for name, fn in PARTS.items():
        if name == "presence" or not re.search(WANTS.get(name, "$^"), t):
            continue
        try:
            lines += fn(app)
        except Exception as e:
            log.debug("world %s: %s", name, e)
    return ("[What you know right now: answer from this, never guess past it. Ages are given: a print is finished only "
            "if it says so]\n" + "\n".join(f"- {x}" for x in lines))[:limit]
