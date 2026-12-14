"""The company, watched: Batsy looks ahead and tells you what will go wrong before it does.

Every half hour it reads the queue and the orders (nothing is changed) and speaks up, once a day per thing, about:
  DEADLINE  an order whose remaining print time won't fit before its due date (or only just does)
  PRICE     an order priced below what it really costs to make
  FILAMENT  the queue needs more filament than the spools hold
  MONEY     delivered orders still unpaid for a week
The wording is a sentence you could act on ("PD-2612-002 needs 71 h of printing and is due in 6 days: start the Face Shell
today"), not a number.
"""
import datetime as dt
import json
import logging
import threading
import time

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.bizwatch")
SEEN = DATA_DIR / "bizwatch_seen.json"
HOURS_PER_DAY = 20.0   # realistic printing hours in a day (bed changes, checking, things going wrong)


def _seen() -> dict:
    try:
        return json.loads(SEEN.read_text())
    except (OSError, ValueError):
        return {}


def _once(key: str, seen: dict, days: float = 1.0) -> bool:
    if time.time() - seen.get(key, 0) < days * 86400:
        return False
    seen[key] = time.time()
    return True


def _due_ts(due: str) -> float | None:
    try:
        return dt.datetime.strptime(str(due)[:10], "%Y-%m-%d").replace(hour=18).timestamp()
    except ValueError:
        return None


def findings(now: float | None = None) -> list[tuple[str, str]]:
    """[(key, sentence)] of everything worth saying right now."""
    from batsy.shop import db, jobs

    now = now or time.time()
    out: list[tuple[str, str]] = []
    q = jobs.queue_list()
    by_order: dict[int, dict] = {}
    for j in q:
        o = by_order.setdefault(j["order_id"], {"left": 0.0, "end": 0.0, "grams": 0.0})
        o["left"] += j["left_hours"]
        o["end"] = max(o["end"], j["starts_in_h"] + j["left_hours"])
        o["grams"] += (j.get("plate_grams") or 0) * max(0, (j.get("copies") or 1) - (j.get("done_copies") or 0))
    for oid, v in by_order.items():
        try:
            o = jobs.order(oid)
        except Exception:
            continue
        if not o or o.get("status") in ("delivered", "cancelled"):
            continue
        code, due = o.get("code"), _due_ts(o.get("due") or "")
        if due:
            days = (due - now) / 86400
            need_days = v["end"] / HOURS_PER_DAY
            if days <= 0:
                out.append((f"late:{oid}", f"{code} was due {o['due']} and still has {v['left']:.0f} hours of printing left."))
            elif need_days > days:
                out.append((f"deadline:{oid}", f"{code} needs {v['end']:.0f} more hours of printing but is due in {days:.0f} days "
                            f"(about {need_days:.0f} days of printing): it won't make {o['due']} unless something is dropped or printed faster."))
            elif need_days > days * 0.8:
                out.append((f"tight:{oid}", f"{code} is tight: {v['end']:.0f} hours of printing left and {days:.0f} days to {o['due']}."))
        price = o.get("price_override") if o.get("price_override") is not None else o.get("price")
        cost = sum(((p.get("cost") or {}).get("manufacturing") or 0) for p in o.get("parts") or [])
        if price and cost and price < cost:
            out.append((f"price:{oid}", f"{code} is priced ₹{price:.0f} but costs about ₹{cost:.0f} to make: you'd lose ₹{cost - price:.0f}."))
    try:
        from batsy import filament

        have = sum(s["left_g"] for s in filament.spools())
        need = sum(v["grams"] for v in by_order.values())
        if have and need > have * 0.9:
            out.append(("filament", f"The queue needs about {need:.0f} g of filament and the spools hold {have:.0f} g: order more before you run out."))
    except Exception:
        pass
    try:
        for r in db.q("SELECT code, price, price_override, paid, delivered FROM orders WHERE status = 'delivered' AND delivered IS NOT NULL"):
            amount = r["price_override"] if r["price_override"] is not None else r["price"]
            if amount and (r["paid"] or 0) < amount and now - float(r["delivered"] or now) > 7 * 86400:
                out.append((f"owed:{r['code']}", f"{r['code']} was delivered over a week ago and ₹{amount - (r['paid'] or 0):.0f} is still unpaid."))
    except Exception:
        log.debug("owed", exc_info=True)
    return out


def start(app) -> None:
    def loop():
        time.sleep(120)
        while True:
            try:
                seen = _seen()
                for key, text in findings():
                    if _once(key, seen):
                        app.announce(text, kind="order")
                SEEN.write_text(json.dumps(seen))
            except Exception:
                log.exception("bizwatch")
            time.sleep(30 * 60)

    threading.Thread(target=loop, daemon=True, name="bizwatch").start()
