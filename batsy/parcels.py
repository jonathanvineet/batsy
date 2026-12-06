"""Parcels on their way, for the cockpit's Connected panel: shipping mails in your Gmail (mail.db) that give a courier
tracking number (Robu's "shipped via Bluedart. Tracking # 90753210881"), and each one's courier status.

Blue Dart: its TrackDart page (no login) says "Records Not Found" until the courier scans the parcel in, then shows the
scans. Checked every 30 minutes in the background; a delivered parcel stays two days, then drops off. Kept in parcels.json.
"""
import html
import json
import logging
import re
import threading
import time
import urllib.request

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.parcels")
FILE = DATA_DIR / "parcels.json"
EVERY = 30 * 60
BLUEDART = "https://www.bluedart.com/web/guest/trackdartresultthirdparty?trackFor=0&trackNo={}"
SHIPPED = re.compile(r"shipped via (?P<courier>[A-Za-z ]+?)\.?\s+Tracking #?\s*(?P<awb>\d{8,14})", re.I)
STATUS = re.compile(r"\b(delivered|out for delivery|in transit|shipment (?:picked up|arrived|further connected|"
                    r"outscan|inscan)[a-z ]*|picked up|arrived at [a-z ]+|undelivered|rto[a-z ]*)\b", re.I)
_lock = threading.Lock()
_busy = threading.Event()


def _load() -> dict:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}


def _from_mail() -> list[dict]:
    """Shipping mails from the last three weeks that name a courier and a tracking number."""
    from batsy import mail

    out = {}
    try:
        rows = mail._db().execute("SELECT t, sender, subject, body FROM mail WHERE t > ? AND body LIKE '%racking #%'",
                                  (time.time() - 21 * 86400,)).fetchall()
    except Exception as e:
        log.debug("mail: %s", e)
        return []
    for t, sender, subject, body in rows:
        m = SHIPPED.search(body or "")
        if not m:
            continue
        shop = (sender or "").split("@")[-1].split(">")[0].split(".")[0].title() or "Parcel"  # info@robu.in -> Robu
        order = re.search(r"order #?\s*(\d{4,})", body, re.I)
        item = re.search(r"SKU Name Price Qty \d+ (.+?) ₹", body)
        out[m["awb"]] = {"awb": m["awb"], "courier": m["courier"].strip(), "shop": shop, "t": t,
                         "order": order[1] if order else "", "item": (item[1] if item else "")[:60]}
    return list(out.values())


FRIENDLY = [(r"out to p/?u|pickup employee", "Being picked up"), (r"out for delivery", "Out for delivery"),
            (r"delivered", "Delivered"), (r"picked up|pickup (?:done|completed)", "Picked up"),
            (r"in ?transit|connected|outscan|departed", "On the way"), (r"arrived|inscan|reached", "Arrived"),
            (r"undelivered|attempt", "Delivery attempt failed"), (r"rto|return", "Returning to sender")]


def _bluedart(awb: str) -> dict:
    """The latest scan: {"status", "raw", "where", "when", "from", "eta"} from Blue Dart's TrackDart page."""
    import datetime as dt

    req = urllib.request.Request(BLUEDART.format(awb), headers={"User-Agent": "Mozilla/5.0"})
    page = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    if "Records Not Found" in page:
        return {"status": "Waiting for Blue Dart pickup"}
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", page, flags=re.S)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " | ", text)))
    text = re.sub(r"\s*(?:\|\s*)+", "|", text)  # one "|" between fields, no spaces around it
    field = lambda name: (re.search(rf"\|{name}\|([^|]+)\|", text) or [None, ""])[1].strip()  # noqa: E731
    raw, frm = field("Status"), field("From")
    eta = field("Expected Date of Delivery") or field("Expected Delivery Date")
    scans = re.findall(r"\|([^|]+)\|([^|]+)\|(\d{1,2} \w{3} \d{4})\|(\d{1,2}:\d{2})\|", text)
    where, when = "", ""
    if scans:
        loc, detail, day, hm = scans[0]  # newest first on the page
        where, raw = loc.strip().title(), raw or detail.strip()
        try:
            when = dt.datetime.strptime(f"{day} {hm}", "%d %b %Y %H:%M").isoformat(timespec="minutes")
        except ValueError:
            when = ""
    status = next((nice for rx, nice in FRIENDLY if re.search(rx, raw, re.I)), raw.capitalize() or "With Blue Dart")
    return {"status": status, "raw": raw, "where": where, "when": when, "from": frm.title(), "eta": eta}


def refresh() -> None:
    if _busy.is_set():
        return
    _busy.set()
    try:
        old = _load().get("parcels", {})
        parcels = {}
        for p in _from_mail():
            prev = old.get(p["awb"], {})
            got, done = {k: prev.get(k) for k in ("status", "raw", "where", "when", "from", "eta")}, prev.get("delivered")
            if not done:
                try:
                    got = _bluedart(p["awb"]) if "dart" in p["courier"].lower() else {"status": f"Shipped via {p['courier']}"}
                except Exception as e:
                    log.debug("bluedart %s: %s", p["awb"], e)
                if (got.get("status") or "").lower().startswith("delivered"):
                    done = time.time()
            if done and time.time() - done > 2 * 86400:
                continue
            parcels[p["awb"]] = {**p, **{k: v for k, v in got.items() if v}, "status": got.get("status") or "Shipped",
                                 "delivered": done}
        with _lock:
            FILE.write_text(json.dumps({"checked": time.time(), "parcels": parcels,
                                        "hidden": [a for a in _load().get("hidden", []) if a in parcels]}, indent=1))
    finally:
        _busy.clear()


TRANSIT_DAYS = 3  # Blue Dart, Pune -> here, usually: the estimate until Blue Dart gives its own date


def _estimate(p: dict) -> str:
    """Blue Dart's expected date once it gives one; until then shipped/picked-up day + the usual days (no Sundays)."""
    import datetime as dt

    if p.get("eta"):
        return p["eta"]
    start = dt.datetime.fromisoformat(p["when"]) if p.get("when") else dt.datetime.fromtimestamp(p["t"])
    day, left = start.date(), TRANSIT_DAYS + (1 if "pickup" in (p.get("status") or "").lower() else 0)
    while left:
        day += dt.timedelta(days=1)
        if day.weekday() != 6:
            left -= 1
    return "est. " + day.strftime("%a %-d %b")


STEPS = ["Ordered", "Being picked up", "Picked up", "On the way", "Arrived", "Out for delivery", "Delivered"]


def cockpit() -> list[dict]:
    """What the Connected panel shows; a fresh check runs in the background when the last one is old."""
    d = _load()
    if time.time() - d.get("checked", 0) > EVERY:
        threading.Thread(target=refresh, daemon=True, name="parcels").start()
    out = []
    hidden = set(d.get("hidden", []))
    for p in sorted(d.get("parcels", {}).values(), key=lambda p: -p["t"]):
        if p.get("delivered") or p["awb"] in hidden:  # delivered: it's here, nothing left to watch (it lingered 2 days)
            continue
        st = p.get("status") or ""
        step = next((i for i, x in enumerate(STEPS) if x.lower() == st.lower()), 0 if "waiting" in st.lower() else 2)
        out.append({**p, "expected": "Delivered" if p.get("delivered") else _estimate(p), "step": step,
                    "steps": len(STEPS) - 1})
    return out


CLEAR = re.compile(r"^(?:please )?(?:remove|clear|hide|delete|take (?:off|away)|get rid of|drop)(?: all)?(?: the| my)?"
                   r"(?: (deliver(?:e?d)|arrived|old))?(?: products?| items?)?(?: (?:orders?|parcels?|deliveries|packages?))"
                   r"(?: that (?:are|were|have been) deliver(?:e?d)| (?:from|off) (?:the )?(?:orders?|cockpit|screen|list))?$"
                   r"|^(?:remove|clear|hide|delete|take off) (?:the )?deliver(?:e?d)(?: ones| products?| items?)?"
                   r"(?: (?:from|off) (?:the )?(?:orders?|cockpit|screen|list))?$")


def handle(app, n: str) -> str | None:
    """"remove the delivered orders" (delivered ones) / "clear the orders" (all of them, until a new one ships)."""
    m = CLEAR.match(n)
    if not m:
        return None
    with _lock:
        d = _load()
        ps = d.get("parcels", {})
        only_done = bool(m.group(1)) or "deliver" in n or "arrived" in n
        gone = [a for a, p in ps.items() if p.get("delivered") or not only_done]
        d["hidden"] = sorted(set(d.get("hidden", [])) | set(gone))
        FILE.write_text(json.dumps(d, indent=1))
    if not gone:
        return "There aren't any delivered orders to remove." if only_done else "There are no orders showing."
    return f"Removed {len(gone)} order{'s' if len(gone) != 1 else ''} from the screen."
