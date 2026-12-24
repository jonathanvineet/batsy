"""DreamForge website orders -> the customer hears from Batsy on WhatsApp, and Batsy remembers them.

  received   a website order lands in PrintDesk (Supabase `orders`, type website_order, not an enquiry): within a
             minute Batsy links it into her own orders (sync.link: the customer, the items, the notes; the same order
             PrintDesk's "Slice" opens later) and sends the customer "we've got your order" with its summary page,
             <site>/order/<uuid>.
  confirmed  the order is confirmed: in Batsy (jobs.confirm, after Slice) or on PrintDesk's board ("Start print" moves
             it to printing): the customer gets "confirmed, ₹X, queued" with the same link. Once per order.
  replies    a private WhatsApp message from a customer's number (n8n passes every private message on) goes to the
             company group with who they are and which order it is. Batsy never answers a customer herself.

The summary page's address: [shop] site_url in Batsy's config, else DREAMFORGE_SITE_URL. Until one is set nothing is
sent (the orders are still remembered); messages that couldn't go out are retried for two days, then dropped, so a
customer never gets a stale "we've got your order".
"""
import logging
import os
import re
import threading
import time
import urllib.parse
from datetime import datetime, timezone

from batsy.shop import db

log = logging.getLogger("batsy.shop.weborders")
WHO = "DreamForge site"
RETRY_FOR = 2 * 86400
CONFIRMED_ON_BOARD = ("printing", "ready_for_delivery", "delivered")
_app = None
_lock = threading.Lock()


def _table() -> None:
    db.run("CREATE TABLE IF NOT EXISTS web_orders (sid TEXT PRIMARY KEY, order_id INTEGER, name TEXT, phone TEXT, "
           "items TEXT, price REAL, seen REAL, received_sent REAL, confirmed_sent REAL, closed REAL)")
    db.run("CREATE TABLE IF NOT EXISTS web_messages (id INTEGER PRIMARY KEY, sid TEXT, phone TEXT, t REAL, text TEXT)")


# --- small pieces --------------------------------------------------------------------------------------------------
def phone(raw: str) -> str:
    """A customer's number as WhatsApp wants it: an Indian 10-digit number gets 91 in front."""
    d = re.sub(r"\D", "", raw or "")
    if len(d) == 11 and d.startswith("0"):
        d = d[1:]
    if len(d) == 10:
        d = "91" + d
    return d


def site_url(app=None) -> str:
    app = app or _app
    url = ""
    try:
        url = (app.cfg.get("shop.site_url") or "") if app is not None else ""
    except (KeyError, TypeError, AttributeError):
        pass
    return (url or os.environ.get("DREAMFORGE_SITE_URL", "")).strip().rstrip("/")


def link_for(sid: str, app=None) -> str:
    base = site_url(app)
    return f"{base}/order/{sid}" if base else ""


def ref(sid: str) -> str:
    return sid[:8].upper()  # the same "Order #XXXXXXXX" the summary page shows


def _items(desc: str) -> list[str]:
    out = []
    for line in (desc or "").split("\n"):
        line = re.sub(r"\s*\[[0-9a-f-]{36}\]\s*$", "", line, flags=re.I).strip()
        if line:
            out.append(line)
    return out


_dims: dict = {}


def _size(pid: str) -> str:
    """A product's size as the site lists it ("14cm × 10cm × 12cm"), '' when unknown. Remembered, never raises."""
    if pid not in _dims:
        try:
            from batsy.shop import sync

            r = sync._req("GET", f"dreamforge_products?id=eq.{pid}&select=dimensions") or []
            _dims[pid] = str((r[0] if r else {}).get("dimensions") or "").strip()
        except Exception:
            return ""
    return _dims[pid]


def _sized(desc: str) -> list[str]:
    """The order's item lines, each with its size when the site knows it: "1 × Grogu Statue (…) · size 14cm × 10cm × 12cm"."""
    out = []
    for line in (desc or "").split("\n"):
        m = re.search(r"\[([0-9a-f-]{36})\]\s*$", line, flags=re.I)
        text = re.sub(r"\s*\[[0-9a-f-]{36}\]\s*$", "", line, flags=re.I).strip()
        if text:
            size = _size(m.group(1)) if m else ""
            out.append(text + (f" · size {size}" if size else ""))
    return out


def _first(name: str) -> str:
    return (name or "").strip().split(" ")[0] if (name or "").strip() else "there"


def received_text(row: dict, url: str) -> str:
    items = _sized(row.get("item_description") or "")
    shown = items[:4] + ([f"…and {len(items) - 4} more"] if len(items) > 4 else [])
    price = float(row.get("quoted_price") or 0)
    lines = [f"Hi {_first(row.get('customer_name'))}, this is DreamForge. We've got your order #{ref(str(row['id']))}.", ""]
    lines += [f"• {i}" for i in shown]
    lines += ["", f"Estimated price: ₹{price:,.0f} (just an estimate, we'll confirm the final price with you)" if price > 0
              else "Price: we'll confirm it with you after a quick review.",
              f"Your order summary: {url}", "", "We'll message you here as soon as it's confirmed."]
    return "\n".join(lines)


def confirmed_text(w: dict, price: float, url: str) -> str:
    money = f" at ₹{price:,.0f}" if price and price > 0 else ""
    items = _sized(w.get("items") or "")
    listing = ("\n" + "\n".join(f"• {i}" for i in items[:4])) if items else ""
    return (f"Hi {_first(w.get('name'))}, your DreamForge order #{ref(w['sid'])} is confirmed{money} and queued for printing.{listing}\n"
            f"Track it here: {url}")


def _send(number: str, text: str) -> bool:
    from batsy.shop import whatsapp

    return whatsapp.send_to(_app, number, text)


# --- Supabase -> Batsy: new orders, and orders the board moved on --------------------------------------------------
def _since() -> str:
    s = db.setting("weborders.since")
    if not s:  # first run: start from now, so customers from before this existed aren't messaged out of the blue
        s = datetime.now(timezone.utc).isoformat()
        db.set_setting("weborders.since", s)
    return s


def poll() -> None:
    """Once a minute (from start()): new website orders are remembered and greeted; board moves send 'confirmed'."""
    from batsy.shop import sync

    if not sync.enabled():
        return
    _table()
    with _lock:
        since = _since()
        rows = sync._req("GET", "orders?type=eq.website_order&order_mode=neq.enquiry&created_at=gt."
                         + urllib.parse.quote(since) + "&select=*&order=created_at.asc&limit=100") or []
        for row in rows:
            try:
                remember(row)
            except Exception:
                log.exception("weborders: remember %s", row.get("id"))
            if row.get("created_at") and str(row["created_at"]) > since:
                since = str(row["created_at"])
        db.set_setting("weborders.since", since)
        _retry_and_watch()
        _drop_deleted()
        fetch_models()
        try:
            _enquiries()
        except Exception:
            log.exception("weborders: enquiries")
        try:
            _feedback()
        except Exception:
            log.exception("weborders: feedback")


def remember(row: dict) -> dict:
    """A website order -> Batsy's customer + order (made once) and its web_orders row; greets the customer."""
    from batsy.shop import sync

    _table()
    sid = str(row["id"])
    w = db.one("SELECT * FROM web_orders WHERE sid = ?", (sid,))
    if not w:
        o = sync.link(row, WHO)
        db.run("INSERT INTO web_orders (sid, order_id, name, phone, items, price, seen) VALUES (?, ?, ?, ?, ?, ?, ?)",
               (sid, o["id"], row.get("customer_name") or "", phone(row.get("customer_phone") or ""),
                row.get("item_description") or "", float(row.get("quoted_price") or 0), time.time()))
        url = link_for(sid)
        db.event(WHO, "web_order", f"{row.get('customer_name') or 'A customer'} ordered on the website: {o['code']}"
                 + (f" ({url})" if url else ""), f"order:{o['id']}")
        _announce(row, o["code"])
        w = db.one("SELECT * FROM web_orders WHERE sid = ?", (sid,))
    if not w["received_sent"] and not w["closed"]:
        _greet(w, row)
    return db.one("SELECT * FROM web_orders WHERE sid = ?", (sid,))


def _announce(row: dict, code: str = "") -> None:
    """A new website order (or enquiry) is reported in the DreamForge group. Never raises."""
    try:
        from batsy.shop import whatsapp

        enq = str(row.get("order_mode") or "").lower() == "enquiry"
        items = [i for i in str(row.get("item_description") or "").split("\n") if i.strip()]
        shown = "; ".join(i.strip()[:90] for i in items[:3]) + (f" (+{len(items) - 3} more)" if len(items) > 3 else "")
        price = float(row.get("quoted_price") or 0)
        ph = phone(row.get("customer_phone") or "")
        bits = [f"New website {'enquiry' if enq else 'order'}" + (f" {code}" if code else "") + f" (#{ref(str(row['id']))})",
                f"from {row.get('customer_name') or 'a customer'}" + (f", +{ph}" if ph else ", no phone number given"),
                shown or "no items listed"]
        if price > 0 and not enq:
            bits.append(f"estimate ₹{price:,.0f}")
        whatsapp.say(_app, ". ".join(bits) + ".")
    except Exception:
        log.exception("weborders: announce")


FEEDBACK_URL = "https://www.dreamforge.tech/feedback"
FEEDBACK_AFTER = 10 * 60    # a few minutes after "delivered", so it doesn't land while the parcel is still being handed over


def feedback_text(name: str, code: str) -> str:
    return (f"Hi {_first(name)}, thank you for ordering from DreamForge! Your order {code} has been delivered. "
            f"If you have a minute, we'd love to know how it went: {FEEDBACK_URL}\n"
            f"Your feedback helps us get better. If anything isn't right with your order, just reply here and we'll sort it out.")


def _feedback() -> None:
    """An order marked delivered (here, or on the PrintDesk board) -> its customer gets the feedback link on WhatsApp, once.
    Only orders delivered after this was switched on (weborders.feedback_since); needs the customer's phone number."""
    since = db.setting("weborders.feedback_since")
    if not since:
        db.set_setting("weborders.feedback_since", str(time.time()))
        return
    now = time.time()
    for o in db.q("SELECT o.id, o.code, o.delivered, c.name AS cname, c.phone AS cphone, w.name AS wname, w.phone AS wphone "
                  "FROM orders o LEFT JOIN customers c ON c.id = o.customer_id LEFT JOIN web_orders w ON w.order_id = o.id "
                  "WHERE o.status = 'delivered' AND o.delivered > ? AND o.delivered < ?", (float(since), now - FEEDBACK_AFTER)):
        if db.setting(f"feedback.sent.{o['id']}"):
            continue
        to = phone(o["wphone"] or o["cphone"] or "")
        if len(to) < 10:
            db.set_setting(f"feedback.sent.{o['id']}", "no number")
            db.event(WHO, "feedback", f"{o['code']}: no phone number, so no feedback request was sent", f"order:{o['id']}")
            continue
        if _send(to, feedback_text(o["wname"] or o["cname"], o["code"])):
            db.set_setting(f"feedback.sent.{o['id']}", str(now))
            db.event(WHO, "feedback", f"Sent {o['wname'] or o['cname']} the feedback link on WhatsApp ({o['code']} was delivered)", f"order:{o['id']}")


def _enquiries() -> None:
    """Website enquiries (no order yet) are reported in the group too; the customer is not messaged by Batsy."""
    from batsy.shop import sync

    since = db.setting("weborders.since_enq")
    if not since:
        db.set_setting("weborders.since_enq", datetime.now(timezone.utc).isoformat())
        return
    rows = sync._req("GET", "orders?order_mode=eq.enquiry&created_at=gt." + urllib.parse.quote(since)
                     + "&select=*&order=created_at.asc&limit=50") or []
    for row in rows:
        _announce(row)
        if row.get("created_at") and str(row["created_at"]) > since:
            since = str(row["created_at"])
    if rows:
        db.set_setting("weborders.since_enq", since)


BUCKET = "website-order-models"   # the site's private bucket: <order id>/<file>.stl, what the customer uploaded with the order


def _storage(path: str, body: dict | None = None, raw: bool = False):
    """Supabase Storage with the service credentials Batsy already holds (never shown)."""
    import json
    import urllib.request

    from batsy.shop import sync

    c = sync.creds()
    if not c:
        raise RuntimeError("no Supabase credentials")
    req = urllib.request.Request(c["url"].rstrip("/") + path, json.dumps(body).encode() if body is not None else None,
                                 {"apikey": c["key"], "Authorization": "Bearer " + c["key"], "Content-Type": "application/json"})
    data = urllib.request.urlopen(req, timeout=120).read()
    return data if raw else json.loads(data)


def fetch_models() -> None:
    """Files customers uploaded with a website order are downloaded into Batsy's shop files and attached to the order as
    parts, so they are measured and sliced in the background: ready to slice. Each file once. Never raises."""
    from batsy.shop import quote

    try:
        db.run("CREATE TABLE IF NOT EXISTS web_files (sid TEXT, name TEXT, got REAL, PRIMARY KEY (sid, name))")
        rows = db.q("SELECT w.sid, w.order_id, o.code, o.status FROM web_orders w JOIN orders o ON o.id = w.order_id "
                    "WHERE w.closed IS NULL AND o.status NOT IN ('delivered', 'cancelled') AND w.seen > ?", (time.time() - 7 * 86400,))
        for r in rows:
            try:
                listing = _storage(f"/storage/v1/object/list/{BUCKET}", {"limit": 100, "prefix": r["sid"]})
            except Exception:
                return   # no storage access right now: next minute
            names = [o["name"] for o in listing if o.get("name") and "." in o["name"] and not o["name"].startswith(".")]
            have = {x["name"] for x in db.q("SELECT name FROM web_files WHERE sid = ?", (r["sid"],))}
            fresh = [n for n in names if n not in have]
            got = []
            for n in fresh:
                try:
                    data = _storage(f"/storage/v1/object/authenticated/{BUCKET}/{urllib.parse.quote(r['sid'])}/{urllib.parse.quote(n)}", raw=True)
                    if len(data) > 200 * 1024 * 1024:
                        raise ValueError("file too big")
                    from batsy.shop import jobs  # noqa: F401  (the order exists)
                    from batsy.config import DATA_DIR

                    d = DATA_DIR / "shop" / "files" / "website" / r["code"]
                    d.mkdir(parents=True, exist_ok=True)
                    safe = re.sub(r"[^\w .()+-]", "_", n)[:120] or "model.stl"
                    src = d / safe
                    src.write_bytes(data)
                    from batsy.shop import intake

                    res = intake.attach(r["order_id"], src, "website", "website")   # models, zips, reference photos: one door
                    if res["ok"] and res["parts"] and not res["duplicate"]:
                        got.append(safe)
                    db.run("INSERT OR IGNORE INTO web_files (sid, name, got) VALUES (?, ?, ?)", (r["sid"], n, time.time()))
                except Exception:
                    log.exception("weborders: model %s of %s", n, r["code"])
            if got:
                db.event(WHO, "web_order", f"{r['code']}: downloaded the customer's model file(s) {', '.join(got)}: measuring and slicing", f"order:{r['order_id']}")
                from batsy.shop import whatsapp

                whatsapp.say(_app, f"{r['code']}: the customer's model file{'s' if len(got) > 1 else ''} ({', '.join(got)[:200]}) "
                                   f"downloaded and attached to the order. Slicing now, so it is ready to print.")
    except Exception:
        log.exception("weborders: fetch_models")


def _greet(w: dict, row: dict) -> bool:
    url = link_for(w["sid"])
    if not url or not w["phone"]:
        return False
    if _send(w["phone"], received_text(row, url)):
        db.run("UPDATE web_orders SET received_sent = ? WHERE sid = ?", (time.time(), w["sid"]))
        db.event(WHO, "web_order", f"Told {w['name'] or w['phone']} on WhatsApp their order #{ref(w['sid'])} arrived", f"order:{w['order_id']}")
        return True
    return False


def _retry_and_watch() -> None:
    """Greetings that didn't go out yet, and open orders the team moved to printing on the board."""
    from batsy.shop import sync

    now = time.time()
    open_ = db.q("SELECT * FROM web_orders WHERE closed IS NULL AND (received_sent IS NULL OR confirmed_sent IS NULL)")
    if not open_:
        return
    ids = ",".join(w["sid"] for w in open_)
    live = {str(r["id"]): r for r in (sync._req("GET", f"orders?id=in.({ids})&select=*") or [])}
    for w in open_:
        row = live.get(w["sid"])
        too_old = now - (w["seen"] or now) > RETRY_FOR
        status = str((row or {}).get("status") or "").lower()
        if status == "cancelled" or (too_old and not w["received_sent"]):
            db.run("UPDATE web_orders SET closed = ? WHERE sid = ?", (now, w["sid"]))
            continue
        if row and not w["received_sent"]:
            _greet(w, row)
        if row and status in CONFIRMED_ON_BOARD and not w["confirmed_sent"]:
            confirmed(w["order_id"], float(row.get("quoted_price") or 0))


_missing: dict[str, int] = {}  # site order id -> polls in a row it wasn't found


def _drop_deleted() -> None:
    """Orders the team deleted in PrintDesk: a website order still only a quote here is cancelled here too (so it leaves
    the open list). Needs the site to say so twice in a row; anything already confirmed or printing is left alone."""
    from batsy.shop import sync

    rows = db.q("SELECT w.sid, w.order_id, o.code FROM web_orders w JOIN orders o ON o.id = w.order_id "
                "WHERE w.closed IS NULL AND o.status = 'quote'")
    if not rows:
        return
    ids = ",".join(r["sid"] for r in rows)
    got = sync._req("GET", f"orders?id=in.({ids})&select=id")
    if got is None:
        return
    live = {str(r["id"]) for r in got}
    now = time.time()
    for r in rows:
        if r["sid"] in live:
            _missing.pop(r["sid"], None)
            continue
        _missing[r["sid"]] = _missing.get(r["sid"], 0) + 1
        if _missing[r["sid"]] < 2:
            continue
        db.update("orders", r["order_id"], status="cancelled", updated=now)
        db.run("UPDATE web_orders SET closed = ? WHERE sid = ?", (now, r["sid"]))
        db.event(WHO, "web_order", f"{r['code']} was deleted in PrintDesk: cancelled here too", f"order:{r['order_id']}")
        log.info("weborders: %s deleted on the site: cancelled", r["code"])


def row_of(oid: int) -> dict | None:
    _table()
    return db.one("SELECT * FROM web_orders WHERE order_id = ?", (oid,))


def send_invoice(app, oid: int) -> tuple[bool, str]:
    """The customer's invoice PDF (the newest made for the order, else a new one) to the customer's WhatsApp."""
    from batsy.shop import customer_invoice, whatsapp

    w = row_of(oid)
    if not w or len(w.get("phone") or "") < 11:
        return False, "That order has no complete customer phone number, so I can't send it."
    code = (db.get("orders", oid) or {}).get("code", "")
    pdfs = sorted(customer_invoice.OUT.glob(f"INV-{code}-*.pdf"), key=lambda f: f.stat().st_mtime)
    pdf = pdfs[-1] if pdfs else customer_invoice.build(code)
    name = _first(w.get("name"))
    if not whatsapp.send_file_to(app, w["phone"], pdf, f"Hi {name}, here is your DreamForge invoice for order #{ref(w['sid'])}. Thank you!"):
        return False, "The invoice didn't go out (WhatsApp didn't take it). Nothing was sent."
    db.event(WHO, "web_order", f"Sent {w.get('name') or w['phone']} their invoice {pdf.stem} on WhatsApp", f"order:{oid}")
    return True, f"Sent the invoice to {w.get('name') or 'the customer'} on WhatsApp."


# --- Batsy -> customer: confirmed ----------------------------------------------------------------------------------
def confirmed(oid: int, price: float = 0.0) -> bool:
    """The order was confirmed (jobs.confirm, or the board): tell the customer once. Never raises."""
    try:
        _table()
        w = db.one("SELECT * FROM web_orders WHERE order_id = ?", (oid,))
        if not w or w["confirmed_sent"] or w["closed"]:
            return False
        url = link_for(w["sid"])
        if not url or not w["phone"]:
            return False
        if not price:
            from batsy.shop import jobs

            o = jobs.order(oid) or {}
            price = float(o.get("charge") or 0) or float(w["price"] or 0)
        if _send(w["phone"], confirmed_text(w, price, url)):
            db.run("UPDATE web_orders SET confirmed_sent = ?, received_sent = coalesce(received_sent, ?) WHERE sid = ?",
                   (time.time(), time.time(), w["sid"]))
            db.event(WHO, "web_order", f"Told {w['name'] or w['phone']} on WhatsApp their order #{ref(w['sid'])} is confirmed", f"order:{oid}")
            return True
    except Exception:
        log.exception("weborders: confirmed %s", oid)
    return False


# --- customer -> Batsy: a private message ---------------------------------------------------------------------------
def customer(number: str) -> dict | None:
    """The newest website order from this number (with its Batsy order code), or None."""
    _table()
    n = phone(number)
    if not n:
        return None
    w = db.one("SELECT * FROM web_orders WHERE phone = ? ORDER BY seen DESC LIMIT 1", (n,))
    if not w:
        return None
    o = db.get("orders", w["order_id"]) or {}
    w["code"], w["status"] = o.get("code", ""), o.get("status", "")
    w["count"] = (db.one("SELECT count(*) AS n FROM web_orders WHERE phone = ?", (n,)) or {}).get("n", 1)
    return w


def heard(app, number: str, text: str) -> str:
    """A customer wrote to Batsy's number: kept, and the group is told who it is. Batsy doesn't answer. '' = not a customer."""
    w = customer(number)
    if not w:
        return ""
    db.run("INSERT INTO web_messages (sid, phone, t, text) VALUES (?, ?, ?, ?)", (w["sid"], w["phone"], time.time(), text[:1000]))
    db.event(WHO, "customer_msg", f"{w['name']} ({w['code']}) on WhatsApp: {text[:300]}", f"order:{w['order_id']}")
    try:
        from batsy.shop import whatsapp

        more = f", {w['count']} website orders" if w["count"] > 1 else ""
        url = link_for(w["sid"], app)
        whatsapp.say(app, f"Customer {w['name']} (+{w['phone']}, order #{ref(w['sid'])} / {w['code']}, {w['status'] or 'open'}{more}) "
                     f"wrote on WhatsApp: \"{text[:400]}\"" + (f"\n{url}" if url else "") + "\nI haven't answered. Tell me what to say.")
        whatsapp._mem_note("company", f"customer {w['name']}", text, text)  # so the group's "what did they ask" works
    except Exception:
        log.exception("weborders heard")
    return w["name"]


def reply(app, who: str, text: str) -> str:
    """An admin's answer to a website customer, sent from DreamForge's number. who = order code or name; '' = whoever wrote last."""
    _table()
    text = (text or "").strip()
    if not text:
        return "What should I tell them?"
    w = None
    who = (who or "").strip()
    if who:
        row = db.one("SELECT o.id FROM orders o WHERE upper(o.code) = upper(?)", (who,))
        if row:
            w = db.one("SELECT * FROM web_orders WHERE order_id = ? ORDER BY seen DESC LIMIT 1", (row["id"],))
        if not w:
            w = db.one("SELECT * FROM web_orders WHERE lower(name) LIKE ? ORDER BY seen DESC LIMIT 1", ("%" + who.lower() + "%",))
    else:
        last = db.one("SELECT sid FROM web_messages ORDER BY t DESC LIMIT 1")
        if last:
            w = db.one("SELECT * FROM web_orders WHERE sid = ?", (last["sid"],))
    if not w:
        return "I don't know which customer that is. Give me the order code or their name."
    if not w["phone"] or len(w["phone"]) < 11:
        return f"{w['name'] or 'That customer'} has no complete phone number on the order."
    if not _send(w["phone"], text):
        return "I couldn't send it (WhatsApp didn't take it). Nothing went out."
    db.event(WHO, "web_order", f"Told {w['name'] or w['phone']} on WhatsApp: {text[:300]}", f"order:{w['order_id']}")
    return f"Sent to {w['name'] or w['phone']} (order #{ref(w['sid'])}): \"{text}\""


def start(app) -> None:
    global _app
    _app = app
    _table()

    def loop():
        while True:
            try:
                poll()
            except Exception:
                log.exception("weborders: poll")
            time.sleep(60)

    threading.Thread(target=loop, daemon=True, name="shop-weborders").start()
