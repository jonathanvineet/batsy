"""Spoken order work that must never go wrong: "attach it to Bennett's order", "slice it at 0.12 with supports, 12 cm tall".

Why this exists: "attach it to Bennett order" had no action of its own, so the AI picked "add to the company" and MADE A NEW ORDER
(PD-2612-010, no customer) while Bennett's real order stayed empty. Here the two things are fixed in code, not left to the AI:

  attach_latest(app, who)   the newest model file that is on no order goes onto THAT customer's open order, through the one
                            attach door (shop/intake.py). It never creates an order. No open order for the name -> it says so.
  set_slice(app, text, who) the settings said aloud (layer height, supports, a height in cm/mm) applied to the file's part,
                            and the part re-sliced with them. "12 cm tall" becomes a scale from the model's real height.
"""
import logging
import re
import time
from pathlib import Path

from batsy.shop import db, intake, jobs, quote

log = logging.getLogger("batsy.orderflow")
OPEN = ("quote", "confirmed", "printing", "ready")
DIGITS = {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
          "eight": "8", "nine": "9"}
WORDNUM = {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30}


def open_orders() -> list[dict]:
    rows = db.q("SELECT o.id, o.code, o.status, o.updated, c.name AS customer FROM orders o LEFT JOIN customers c "
                "ON c.id = o.customer_id WHERE o.status IN ('quote','confirmed','printing','ready') ORDER BY o.updated DESC")
    return rows


def find_order(who: str) -> dict | None:
    """The newest open order whose customer (first name or full name) or code matches what was said."""
    from rapidfuzz import fuzz

    w = re.sub(r"[^a-z0-9 -]", " ", who.lower().replace("'s", ""))
    words = [x for x in w.split() if x not in {"the", "a", "an", "order", "for", "customer"}]
    if not words:
        return None
    best = None
    for o in open_orders():
        name = (o["customer"] or "").lower()
        first = name.split()[0] if name.split() else ""
        score = 100 if o["code"].lower() in words or o["code"].lower() == w.strip() else 0
        for x in words:
            if x == first or x in name.split():
                score = max(score, 100)
            elif first and len(x) >= 4:
                score = max(score, fuzz.ratio(x, first))
        if score >= 80 and (not best or score > best[0]):
            best = (score, o)
    return best[1] if best else None


def customer_in(text: str) -> dict | None:
    """An open order whose customer is named somewhere in the text."""
    low = text.lower()
    for o in open_orders():
        name = (o["customer"] or "").lower()
        if name and any(re.search(rf"\b{re.escape(p)}\b", low) for p in name.split() if len(p) >= 4):
            return o
    return None


def latest_model(hours: float = 12) -> Path | None:
    """The newest model file that arrived lately (WhatsApp inbox, the Mac/PC inbox) and is on no order yet."""
    from batsy import colorjob
    from batsy.config import DATA_DIR

    roots = [colorjob.INBOX, Path.home() / "Batsy" / "inbox"]
    seen = []
    for r in roots:
        try:
            seen += [f for f in r.rglob("*") if f.is_file() and f.suffix.lower() in quote.MODELS
                     and time.time() - f.stat().st_mtime < hours * 3600 and "sliced" not in f.parts]
        except OSError:
            pass
    used = {Path(p["file"]).name.lower() for p in db.q("SELECT file FROM parts WHERE file != ''")}
    for f in sorted(seen, key=lambda f: f.stat().st_mtime, reverse=True):
        if f.name.lower() not in used:
            return f
    return None


def attach_latest(app, who: str, path: Path | None = None) -> str:
    o = find_order(who)
    if not o:
        return f"I don't see an open order for {who.strip().title() or 'that name'}. I haven't made one: say \"start an order for {who.strip().title()}\" if you want it."
    f = path or latest_model()
    if not f:
        return "I can't find a model that came in lately and isn't on an order yet. Send it in the group or the app, then say it again."
    r = intake.attach(o["id"], f, "Jonathan", "voice")
    log.info("orderflow: %s -> %s (%s)", f.name, o["code"], r.get("kind"))
    return f"{r.get('say') or 'Attached.'} It's on {o['code']} ({o['customer'] or 'no customer'})."


# --- settings said aloud -------------------------------------------------------------------------------------------------
def _decimal(s: str) -> float | None:
    """"point one two" / "0.12" / ".12" -> 0.12"""
    s = s.lower().strip()
    m = re.search(r"(?:^|\s)0?\.(\d{1,3})\b", s)
    if m:
        return float("0." + m.group(1))
    m = re.search(r"\bpoint\s+((?:(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)\s*){1,3})", s)
    if m:
        return float("0." + "".join(DIGITS[w] for w in m.group(1).split()))
    return None


def parse_settings(text: str) -> dict:
    low = text.lower()
    out: dict = {}
    lh = _decimal(low)
    if lh and 0.04 <= lh <= 0.4:
        out["layer_height"] = lh
    elif re.search(r"\b(?:very (?:good|high) quality|very detailed|best quality|fine|high quality|detailed)\b", low):
        out["layer_height"] = 0.12
    if re.search(r"\b(?:no|without|don'?t (?:want|need)) supports?\b", low):
        out["supports"] = "off"
    elif re.search(r"\b(?:tree|three|free|supports?)\b.{0,12}\bsupports?\b|\bsupports?\b", low):
        out["supports"] = "on"
    m = re.search(r"\b(\d+(?:\.\d+)?|" + "|".join(WORDNUM) + r")\s*(?:cm|centi\w*)\b", low)
    if m:
        out["height_mm"] = float(WORDNUM.get(m.group(1), m.group(1))) * 10
    else:
        m = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:mm|milli\w*)\s*(?:tall|high|height)\b", low)
        if m:
            out["height_mm"] = float(m.group(1))
    return out


def target_part(text: str = "", hours: float = 12) -> dict | None:
    """The part he means: one whose name is in the sentence, else the newest part added lately."""
    words = {w for w in re.findall(r"[a-z0-9]{4,}", re.sub(r"[-_.]", " ", text.lower())) if w not in {"slice", "file", "with", "that", "this"}}
    rows = db.q("SELECT p.* FROM parts p JOIN orders o ON o.id = p.order_id WHERE o.status IN ('quote','confirmed','printing','ready') "
                "AND p.file != '' ORDER BY p.created DESC LIMIT 30")
    for p in rows:
        if words & set(re.findall(r"[a-z0-9]{4,}", re.sub(r"[-_.]", " ", p["name"].lower()))):
            return p
    fresh = [p for p in rows if time.time() - (p["created"] or 0) < hours * 3600]
    return fresh[0] if fresh else None


def set_slice(app, text: str) -> str | None:
    """None when the sentence has no settings in it (the caller then does what it did before)."""
    s = parse_settings(text)
    if not s:
        return None
    p = target_part(text)
    if not p:
        return "I don't see a file on an order to slice. Attach it to the order first."
    opts = {k: v for k, v in s.items() if k in ("layer_height", "supports")}
    if "supports" in opts and opts["supports"] == "on":
        opts["supports"] = "on"
    notes = []
    if s.get("height_mm"):
        size = (p.get("estimate") or {}).get("size_mm") or []
        if len(size) == 3 and size[2]:
            cur = float((p.get("options") or {}).get("scale_pct") or 100)
            base_z = size[2] / (cur / 100)  # the height as the file came
            opts["scale_pct"] = round(s["height_mm"] / base_z * 100, 2)
            notes.append(f"{s['height_mm'] / 10:g} cm tall (scaled to {opts['scale_pct']:g}%)")
    if "layer_height" in opts:
        notes.append(f"{opts['layer_height']:g} mm layers")
    if opts.get("supports") == "on":
        notes.append("tree supports")
    elif opts.get("supports") == "off":
        notes.append("no supports")
    if not opts:
        return None
    jobs.set_part(p["id"], "Jonathan", options=opts)
    o = db.get("orders", p["order_id"])
    log.info("orderflow: part %s options %s", p["id"], opts)
    return f"Slicing {p['name']} on {o['code']}: " + ", ".join(notes) + ". It takes a while; the grams and hours land on the order when it's done."


def situation() -> str:
    """A few lines for the AI: the open orders, the files that arrived and are on no order, who was just discussed. Empty when
    there is nothing open. This is what lets "attach it to Bennett's order" mean one file and one order."""
    from batsy import understand

    rows = open_orders()
    if not rows:
        return ""
    lines = ["WHAT IS OPEN IN THE SHOP RIGHT NOW (use this to resolve it / that file / that order / the customer's name, even when the "
             "words were misheard; never make a new order for a customer who has an open one):"]
    for o in rows[:8]:
        parts = [p["name"] + (" [sliced]" if p["status"] == "sliced" else " [slicing]" if p["status"] == "slicing" else "")
                 for p in db.q("SELECT name, status FROM parts WHERE order_id = ?", (o["id"],))]
        lines.append(f"- {o['code']} {o['customer'] or 'no customer'}: {o['status']}" + (f", files: {', '.join(parts)}" if parts else ", no file yet"))
    f = latest_model()
    if f:
        lines.append(f"- newest file that arrived and is on no order: {f.name} ({f.stat().st_size // 1_000_000} MB)")
    if understand._focus["name"] and time.time() - understand._focus["t"] < 1800:
        lines.append(f"- the customer just talked about: {understand._focus['name'].title()}")
    return "\n".join(lines)
