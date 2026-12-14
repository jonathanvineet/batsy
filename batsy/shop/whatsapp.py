"""Batsy in the company's WhatsApp group: @Batsy, mark Rehaan's keychain delivered.

    WhatsApp group -> WAHA (Batsy's own number, linked like WhatsApp Web, on the HP) -> n8n (only the company group,
    only when Batsy is @-mentioned or replied to) -> POST /api/shop/whatsapp here -> a reply n8n posts back, quoting the
    message and @-ing whoever sent it.

Who's asking is the sender's phone number, looked up in wa_people (`batsy shop whatsapp add ...`): the owner is the
admin, everyone else is staff, with exactly PrintDesk's rights (ops.py refuses the money, printing and the price list to
staff). An unknown number gets told to ask the owner. The words go through the same ERP tools the voice uses, acting as
that person, so the receipts are honest ("needs your OK", "queued", never "done" unless it was). A dangerous step asks
first; that person replying "yes" (or "confirm") runs exactly what was asked, nothing new.

n8n proves itself with the key in shop/whatsapp.key (made on first use, readable only by you), header X-Batsy-Key.
"""
import json
import logging
import os
import re
import secrets
import threading
import time
from collections import deque

from batsy.shop import db

log = logging.getLogger("batsy.shop.whatsapp")
KEY_FILE = db.HOME / "whatsapp.key"
MAX_STEPS = 5
YES = re.compile(r"^\W*(?:yes|yep|yeah|y|ok(?:ay)?|confirm(?:ed)?|go ahead|do it|haan|ha|sari)\W*$", re.I)
NO = re.compile(r"^\W*(?:no|nope|cancel|stop|don'?t|wait)\W*$", re.I)
STAFF_TOOLS = ("erp_orders", "erp_quote", "erp_production")  # staff: orders, quotes, the queue (ops.py guards the rest)
_hist: dict[str, deque] = {}
_locks: dict[str, threading.Lock] = {}

SYSTEM = """You are Batsy, the assistant inside DreamForge's company WhatsApp group (a 3D printing company in Chennai,
owner {owner}). {name} ({role}) just messaged you. Use the tools to do what they ask or to look things up; never claim
something is done unless a tool said so. If a tool says it needs confirmation, tell them to reply "yes". If it's unclear
which order they mean, ask. Reply like a teammate on WhatsApp: 1-3 short lines, no markdown headings, *bold* only for
an order name, amounts in ₹. Today is {today}."""


def key() -> str:
    db.HOME.mkdir(parents=True, exist_ok=True)
    if not KEY_FILE.exists():
        KEY_FILE.write_text(secrets.token_urlsafe(32))
        os.chmod(KEY_FILE, 0o600)
    return KEY_FILE.read_text().strip()


def _table() -> None:
    db.run("CREATE TABLE IF NOT EXISTS wa_people (phone TEXT PRIMARY KEY, name TEXT, role TEXT DEFAULT 'staff', added REAL)")


def digits(phone: str) -> str:
    """'+91 98xxx-xxxxx', '9198xxxxxxxx@c.us', '98xxxxxxxx' -> '9198xxxxxxxx' (10 digits get India's 91)."""
    d = re.sub(r"\D", "", (phone or "").split("@")[0])
    return "91" + d if len(d) == 10 else d


def add(phone: str, name: str, role: str = "staff") -> dict:
    _table()
    p = digits(phone)
    if len(p) < 11:
        raise ValueError(f"{phone!r} isn't a full phone number.")
    db.run("INSERT OR REPLACE INTO wa_people (phone, name, role, added) VALUES (?,?,?,?)",
           (p, name.strip(), "admin" if role == "admin" else "staff", time.time()))
    return {"phone": p, "name": name.strip(), "role": role}


def remove(phone: str) -> None:
    _table()
    db.run("DELETE FROM wa_people WHERE phone = ?", (digits(phone),))


def people() -> list[dict]:
    _table()
    return db.q("SELECT phone, name, role FROM wa_people ORDER BY role, name")


def who(phone: str) -> dict | None:
    _table()
    return db.one("SELECT phone, name, role FROM wa_people WHERE phone = ?", (digits(phone),))


def _clean(text: str) -> str:
    """The message without the @mentions WhatsApp puts in it (@9198xxxxxxxx or @Batsy)."""
    return re.sub(r"@\S+", "", text or "").strip(" ,:-\n")


def handle(app, b: dict) -> dict:
    """{from, name, text, quoted?} -> {reply, to}. `reply` empty = say nothing."""
    sender = digits(str(b.get("from", "")))
    text = _clean(str(b.get("text", "")))[:2000]
    if not sender or not text:
        return {"reply": "", "to": sender}
    person = who(sender)
    owner = app.cfg.get("user.name") or "Jonathan"
    if not person:
        log.info("whatsapp: unknown number %s (%s)", sender, b.get("name"))
        return {"reply": f"I don't know this number yet. Ask {owner} to add you: batsy shop whatsapp add {sender} \"Your name\"",
                "to": sender}
    lock = _locks.setdefault(sender, threading.Lock())
    with lock:  # one turn at a time per person: "yes" can't overtake the question it answers
        try:
            reply = _turn(app, person, text, str(b.get("quoted") or "")[:600], owner)
        except Exception as e:
            log.exception("whatsapp turn")
            reply = f"Something broke on my side ({str(e)[:80]}). Nothing was changed after that point."
    h = _hist.setdefault(sender, deque(maxlen=8))
    h.append({"role": "user", "content": text})
    h.append({"role": "assistant", "content": reply})
    return {"reply": reply, "to": sender}


def _turn(app, person: dict, text: str, quoted: str, owner: str) -> str:
    from batsy import cortex_tools as T, groq, shop_tools  # (shop_tools registers the erp_* tools)
    from batsy.shop import erp, ops

    actor = erp.person(person["name"], person["role"])
    if YES.match(text):
        r = ops.confirm_last(app, actor)
        return erp.spoken(r)[0]
    if NO.match(text) and ops.PENDING.pop(actor["name"], None):
        return "Okay, cancelled. Nothing was changed."
    if not groq.ready():
        return "My brain is offline right now (no Groq). Try again in a minute."

    names = [n for n in T.TOOLS if n.startswith("erp_") and (person["role"] == "admin" or n in STAFF_TOOLS)]
    asked = text if not quoted else f"{text}\n\n(They're replying to: \"{quoted}\")"
    msgs = [{"role": "system", "content": SYSTEM.format(owner=owner, name=person["name"], role=person["role"],
                                                        today=time.strftime("%A %d %B %Y"))},
            *list(_hist.get(person["phone"], [])),
            {"role": "user", "content": asked}]
    shop_tools.acting.actor = actor
    try:
        for _ in range(MAX_STEPS):
            content, calls = groq.chat(msgs, tools=T.spec(names), max_tokens=400)
            content = re.sub(r"(?s)<think>.*?</think>", "", content or "").strip()
            if not calls:
                return content or "Done looking; nothing to report."
            msgs.append({"role": "assistant", "content": content, "tool_calls": calls})
            for c in calls:
                name, args = c["function"]["name"], c["function"].get("arguments") or {}
                receipt, ok = T.run(app, name, args) if name in names else (f"{person['name']} can't use {name}.", False)
                log.info("whatsapp %s: %s %s -> %s %s", person["name"], name, str(args)[:80], ok, receipt[:80])
                msgs.append({"role": "tool", "tool_name": name, "content": receipt[:900]})
        return "I got tangled up on that one. Say it again a bit more simply?"
    finally:
        shop_tools.acting.actor = None


def notify_url(app) -> str:
    """Where Batsy posts to the group on her own (n8n's 'Batsy says' webhook); '' = not set up."""
    try:
        return app.cfg.get("shop.whatsapp_notify") or ""
    except (KeyError, TypeError):
        return ""


def say(app, text: str) -> bool:
    """Post a line to the company group through n8n (a print finished, a new order). Never raises."""
    url = notify_url(app)
    if not url or not text:
        return False
    import urllib.request

    try:
        req = urllib.request.Request(url, json.dumps({"text": text}).encode(),
                                     {"Content-Type": "application/json", "X-Batsy-Key": key()})
        urllib.request.urlopen(req, timeout=8).read()
        return True
    except Exception as e:
        log.warning("whatsapp say: %s", e)
        return False
