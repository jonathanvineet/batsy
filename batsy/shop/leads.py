"""Customer leads for DreamForge: find them, write the message, keep the pipeline, and follow up.

What it does (the backend the Instagram page and Batsy's chat both use):
  find      every morning (6 AM) Claude searches the public web for businesses and people in Chennai (and online) who
            could use custom 3D printing: cafes and gift shops (branded keychains, signs), startups and product
            designers (prototypes), colleges and project teams, event planners, hobbyists with a public shop. Only
            what is public: a business's own name, its public Instagram handle or contact, and why it fits.
  score     by fit (what we print), how reachable it is and how recent its activity is.
  draft     a short personal message for each, from what is known about them (no template blast).
  approve   NOTHING is sent without a yes from an admin, for each message (Batsy asks in the group / chat).
  send      only where it is allowed:
              - Instagram: a reply to someone who messaged or commented first (official Messaging API; Meta allows
                that within 24 h of their message / 7 days of a comment). Cold DMs to strangers are NOT sent: the
                official API does not allow them and bulk automated DMs get the account restricted. Those drafts are
                handed over to be sent by hand (copy the text, open the profile), or sent as WhatsApp/email where the
                business publishes one.
  follow up one reminder after 3 days of no reply, then it stops. "Stop" / "not interested" ends contact for good.
  limits    10 new leads a day, 15 messages a day, never the same lead twice inside 14 days.

Tables: leads (one row per prospect), lead_events (what happened, when).
"""
import json
import logging
import re
import threading
import time

from batsy.config import DATA_DIR
from batsy.shop import db

log = logging.getLogger("batsy.leads")
STATE = DATA_DIR / "shop" / "leads_state.json"
NEW_PER_DAY = 10
SENDS_PER_DAY = 15
COOL_DAYS = 14
FOLLOW_AFTER_DAYS = 3
STATUSES = ("found", "drafted", "approved", "sent", "replied", "won", "lost", "skip", "stop")

_ABOUT_FALLBACK = ("DreamForge is a Chennai-based engineering and fabrication team: 3D printing, CAD, custom software, AI and "
                   "automation, electronics and IoT.")


def _about() -> str:
    from batsy.shop import company

    return company.short() or _ABOUT_FALLBACK


def _tables() -> None:
    db.run("""CREATE TABLE IF NOT EXISTS leads (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, handle TEXT, kind TEXT, city TEXT,
              channel TEXT, contact TEXT, source TEXT, why TEXT, score REAL, status TEXT DEFAULT 'found', draft TEXT, basis TEXT,
              found REAL, contacted REAL, follow_at REAL, notes TEXT, key TEXT UNIQUE)""")
    db.run("CREATE TABLE IF NOT EXISTS lead_events (id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER, t REAL, kind TEXT, text TEXT)")


def _log(lead_id: int, kind: str, text: str = "") -> None:
    db.insert("lead_events", lead_id=lead_id, t=time.time(), kind=kind, text=text[:500])


def _key(name: str, handle: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (handle or name or "").lower().lstrip("@"))[:60]


def get(ref) -> dict | None:
    _tables()
    ref = str(ref or "").strip()
    if ref.isdigit():
        r = db.q("SELECT * FROM leads WHERE id = ?", (int(ref),))
    else:
        r = db.q("SELECT * FROM leads WHERE lower(name) LIKE ? OR lower(handle) LIKE ? ORDER BY id DESC LIMIT 1",
                 (f"%{ref.lower().lstrip('@')}%",) * 2)
    return r[0] if r else None


def add(name: str, handle: str = "", kind: str = "", city: str = "Chennai", why: str = "", source: str = "manual",
        contact: str = "", channel: str = "", basis: str = "public business", score: float = 50) -> dict:
    """A lead, new or already known (then the known one comes back, untouched)."""
    _tables()
    key = _key(name, handle)
    if not key:
        raise ValueError("a lead needs a name or a handle")
    row = db.q("SELECT * FROM leads WHERE key = ?", (key,))
    if row:
        return {**row[0], "existing": True}
    handle = ("@" + handle.lstrip("@")) if handle else ""
    lid = db.insert("leads", name=name[:120], handle=handle[:80], kind=kind[:40], city=city[:60], channel=channel or ("instagram" if handle else ""),
                    contact=contact[:160], source=source[:80], why=why[:300], score=score, status="found", basis=basis[:60],
                    found=time.time(), key=key)
    _log(lid, "found", f"{source}: {why}")
    return db.q("SELECT * FROM leads WHERE id = ?", (lid,))[0]


def _contacted_today() -> int:
    t0 = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
    return db.q("SELECT COUNT(*) n FROM leads WHERE contacted >= ?", (t0,))[0]["n"]


# --- finding and drafting (Claude, public pages only) --------------------------------------------------------------------
FIND = """You help DreamForge find customers. {about}
Search the public web for {n} NEW businesses or people in {where} who could plausibly order custom 3D printed items: cafes,
restaurants, gift and stationery shops, startups and product designers, colleges and student project teams, event planners,
interior and signage shops, collectors and hobby sellers. Use only public information a business shows about itself.
Do not include any of these (already known): {known}.
Reply with ONLY a JSON array, each item:
{{"name":"","handle":"public Instagram handle without @, or empty","kind":"cafe|gift shop|startup|college|events|signage|hobby|other","city":"","contact":"public business email, phone or website, or empty","why":"one sentence: what they could order from us","score":0-100}}
Never invent a handle or contact: leave it empty if you did not see it."""

DRAFT = """Write ONE short direct message (under 280 characters, plain text, no emoji, no hashtags, no fake urgency; never promise free samples, discounts, prices or timelines we have not given) from DreamForge to
this business. {about} Mention one specific thing about them and one thing we could make for them, and end with an easy question.
Business: {name} ({kind}, {city}). Why they fit: {why}.
Reply with ONLY the message."""


def _json_list(txt: str) -> list:
    m = re.search(r"\[.*\]", txt or "", re.S)
    try:
        return json.loads(m.group(0)) if m else []
    except ValueError:
        return []


def find(app, n: int = NEW_PER_DAY, where: str = "Chennai, India (or online)") -> list[dict]:
    from batsy import claude_code

    _tables()
    known = ", ".join(r["name"] for r in db.q("SELECT name FROM leads ORDER BY id DESC LIMIT 80")) or "none yet"
    out = claude_code.run(FIND.format(about=_about(), n=n, where=where, known=known), "lead finder", timeout=600, cfg=getattr(app, "cfg", None),
                          args=["--allowedTools", "WebSearch,WebFetch"])
    added = []
    for e in _json_list(out)[:n]:
        if not isinstance(e, dict) or not e.get("name"):
            continue
        try:
            lead = add(str(e["name"]), str(e.get("handle") or ""), str(e.get("kind") or ""), str(e.get("city") or "Chennai"),
                       str(e.get("why") or ""), "web search", str(e.get("contact") or ""), score=float(e.get("score") or 50))
        except ValueError:
            continue
        if not lead.get("existing"):
            added.append(lead)
    log.info("leads: found %d new", len(added))
    return added


def draft(app, lead: dict) -> str:
    from batsy import claude_code

    msg = claude_code.run(DRAFT.format(about=_about(), name=lead["name"], kind=lead["kind"] or "business", city=lead["city"] or "Chennai",
                                       why=lead["why"] or "could use custom printed pieces"), "lead draft", timeout=120, cfg=getattr(app, "cfg", None))
    msg = re.sub(r"\s+", " ", (msg or "").strip().strip('"'))[:300]
    if len(msg) < 20 or msg.lower().startswith(("claude", "i can", "i'm unable")):
        return ""
    db.run("UPDATE leads SET draft = ?, status = CASE WHEN status = 'found' THEN 'drafted' ELSE status END WHERE id = ?", (msg, lead["id"]))
    _log(lead["id"], "drafted", msg)
    return msg


def morning(app) -> dict:
    """The 6 AM job: new leads, a draft for each, a note in the brain. Nothing is sent."""
    added = find(app)
    drafted = sum(1 for l in added if draft(app, l))
    brain()
    return {"found": len(added), "drafted": drafted}


# --- the pipeline ----------------------------------------------------------------------------------------------------
def setstatus(ref, status: str, note: str = "") -> str:
    lead = get(ref)
    if not lead:
        return "I don't know that lead."
    if status not in STATUSES:
        return f"Status is one of {', '.join(STATUSES)}."
    extra = {"sent": ", contacted = ?, follow_at = ?"}.get(status, "")
    now = time.time()
    if status == "sent":
        db.run("UPDATE leads SET status = ?, contacted = ?, follow_at = ? WHERE id = ?", (status, now, now + FOLLOW_AFTER_DAYS * 86400, lead["id"]))
    elif status in ("replied", "won", "lost", "skip", "stop"):
        db.run("UPDATE leads SET status = ?, follow_at = NULL WHERE id = ?", (status, lead["id"]))
    else:
        db.run("UPDATE leads SET status = ? WHERE id = ?", (status, lead["id"]))
    _log(lead["id"], status, note)
    brain()
    return f"{lead['name']}: {status}."


def can_contact(lead: dict) -> str:
    """'' when a message may go to this lead now, else the reason it may not."""
    if lead["status"] == "stop":
        return "they asked not to be contacted"
    if lead["contacted"] and time.time() - lead["contacted"] < COOL_DAYS * 86400:
        return f"already contacted {int((time.time() - lead['contacted']) / 86400)} days ago"
    if _contacted_today() >= SENDS_PER_DAY:
        return f"today's limit of {SENDS_PER_DAY} messages is used"
    return ""


def approve(ref) -> str:
    lead = get(ref)
    if not lead:
        return "I don't know that lead."
    if not lead["draft"]:
        return f"{lead['name']} has no message drafted yet."
    why = can_contact(lead)
    if why:
        return f"Not {lead['name']}: {why}."
    db.run("UPDATE leads SET status = 'approved' WHERE id = ?", (lead["id"],))
    _log(lead["id"], "approved", lead["draft"])
    return f"Approved for {lead['name']}: {lead['draft']}"


def _phone(lead: dict) -> str:
    """The business's published phone number from its contact line ('' when there is none)."""
    m = re.search(r"\+?\d[\d ()-]{8,16}\d", lead.get("contact") or "")
    d = re.sub(r"\D", "", m.group(0)) if m else ""
    return ("91" + d) if len(d) == 10 else d


def send(app, ref, via: str = "") -> str:
    """Send the approved message to one lead: Instagram from the company account, or WhatsApp to its published number.
    Only an approved lead goes, one at a time; the daily limit and the 14-day cool-off still apply."""
    lead = get(ref)
    if not lead:
        return "I don't know that lead."
    if lead["status"] != "approved":
        return f"{lead['name']} isn't approved yet ({lead['status']}), so nothing was sent."
    why = can_contact(lead)
    if why:
        return f"Not {lead['name']}: {why}."
    text, handle, phone = lead["draft"], lead["handle"], _phone(lead)
    via = (via or "").lower() or ("instagram" if handle else "whatsapp")
    if via == "instagram":
        if not handle:
            return f"{lead['name']} has no Instagram handle on file."
        from batsy.shop import igdm

        ok, note = igdm.send(handle, text)
    else:
        if not phone:
            return f"{lead['name']} has no phone number on file."
        from batsy.shop import whatsapp

        ok = whatsapp.send_to(app, phone, text)
        note = f"sent to +{phone} on WhatsApp" if ok else "WhatsApp did not take it"
    if not ok:
        _log(lead["id"], "send failed", note)
        return f"Not sent to {lead['name']}: {note}"
    setstatus(lead["id"], "sent", f"{via}: {note}")
    return f"Sent to {lead['name']}: {note}."


def heard(app, number: str, text: str) -> str:
    """A private WhatsApp message from a number we sent a lead's message to: the lead is marked replied and the group is told.
    Batsy never answers it herself (a person decides what to say to a customer)."""
    n = re.sub(r"\D", "", number)
    lead = next((l for l in db.q("SELECT * FROM leads WHERE status IN ('sent','replied')") if n and _phone(l) == n), None)
    if not lead:
        return ""
    if lead["status"] == "sent":
        setstatus(lead["id"], "replied", text[:300])
    try:
        from batsy.shop import whatsapp

        whatsapp.say(app, f"{lead['name']} replied on WhatsApp: \"{text[:400]}\". I haven't answered; tell me what to say.", mention="918122714827")
    except Exception:
        log.exception("leads heard")
    return lead["name"]


def due_followups() -> list[dict]:
    _tables()
    return db.q("SELECT * FROM leads WHERE status = 'sent' AND follow_at IS NOT NULL AND follow_at <= ?", (time.time(),))


def stats() -> dict:
    _tables()
    rows = db.q("SELECT status, COUNT(*) n FROM leads GROUP BY status")
    return {r["status"]: r["n"] for r in rows}


def top(status: str = "", n: int = 10) -> list[dict]:
    _tables()
    if status:
        return db.q("SELECT * FROM leads WHERE status = ? ORDER BY score DESC, id DESC LIMIT ?", (status, n))
    return db.q("SELECT * FROM leads WHERE status NOT IN ('stop','skip','lost') ORDER BY score DESC, id DESC LIMIT ?", (n,))


def line(l: dict) -> str:
    return (f"#{l['id']} {l['name']}" + (f" {l['handle']}" if l["handle"] else "") + f" ({l['kind'] or 'business'}, {l['city']}) [{l['status']}]"
            + (f"\n   {l['why']}" if l["why"] else "") + (f"\n   draft: {l['draft']}" if l["draft"] else ""))


def brain() -> None:
    try:
        from batsy import vault

        if not vault.enabled():
            return
        day = time.strftime("%Y-%m-%d")
        s = stats()
        md = (vault.frontmatter(type="leads", updated=day) + "\n# DreamForge customer leads\n\n" +
              ", ".join(f"{k}: {v}" for k, v in s.items()) + "\n\n" + "\n\n".join(line(l) for l in top(n=40)) + "\n")
        vault.submit(vault.write, vault.path("areas") / "DreamForge" / "Leads" / "Leads.md", md)
    except Exception:
        log.exception("leads: brain note")


def start(app) -> None:
    def state() -> dict:
        try:
            return json.loads(STATE.read_text())
        except (OSError, ValueError):
            return {}

    def loop():
        time.sleep(300)
        while True:
            time.sleep(120)
            try:
                st, lt = state(), time.localtime()
                today = time.strftime("%Y-%m-%d", lt)
                if lt.tm_hour == 6 and st.get("day") != today:
                    st["day"] = today
                    STATE.write_text(json.dumps(st))
                    log.info("leads morning: %s", morning(app))
                if lt.tm_hour >= 10 and st.get("told") != today and 10 <= lt.tm_hour < 20:
                    st["told"] = today
                    STATE.write_text(json.dumps(st))
                    waiting = top("drafted", 20)
                    fu = due_followups()
                    if waiting or fu:
                        from batsy.shop import whatsapp

                        bits = []
                        if waiting:
                            bits.append(f"{len(waiting)} new lead(s) with a message drafted, waiting for a yes. Ask me 'show the leads'.")
                        if fu:
                            bits.append(f"{len(fu)} sent message(s) got no reply in {FOLLOW_AFTER_DAYS} days: {', '.join(x['name'] for x in fu[:5])}.")
                        whatsapp.say(app, " ".join(bits))
            except Exception:
                log.exception("leads loop")

    threading.Thread(target=loop, daemon=True, name="leads").start()
    log.info("leads: new leads 6 AM, nudge 10 AM")
