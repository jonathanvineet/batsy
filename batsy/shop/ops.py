"""Operator intents: what Jonathan (or staff) actually asks for, as functions that return receipts (erp.receipt).

Every function is `fn(app, actor, **args) -> receipt`; `dispatch(app, actor, group, action, args)` is the one door the
voice tools and the web (/api/shop/erp) both use, so roles, confirmations, audit and idempotency are the same everywhere.
Groups: orders, quote, production, reports, admin. (cms, social and supply have their own modules.)
"""
import json
import logging
import math
import re
import time
from pathlib import Path

from batsy.shop import costing, db, erp, jobs, quote, reports, sync
from batsy.shop.erp import Denied, receipt

log = logging.getLogger("batsy.ops")

LOCAL_STATUS = ("quote", "confirmed", "printing", "ready", "delivered", "cancelled")
NEXT = {"quote": ("confirmed",), "confirmed": ("printing", "ready"), "printing": ("ready", "confirmed"),
        "ready": ("delivered", "printing"), "delivered": (), "cancelled": ()}
ADMIN_ONLY_FIELDS = ("price_override", "discount", "paid", "status")


def _owed(o: dict) -> float:
    return round(max(0.0, (o["price_override"] if o.get("price_override") is not None else o.get("price") or 0) - (o.get("paid") or 0)), 2)


def _brief(o: dict) -> dict:
    c = db.get("customers", o["customer_id"]) if o.get("customer_id") else None
    return {"id": o["id"], "code": o["code"], "title": o["title"], "status": o["status"], "customer": (c or {}).get("name"),
            "due": o.get("due"), "erp_id": erp.erp_id_of(o["id"]), "owed": _owed(o)}


# =========================================================================================================== orders
def orders_find(app, actor, ref: str = "", status: str = "", limit: int = 20, **_):
    if ref:
        o, bad = erp.pick(ref)
        if bad:
            return bad
        full = jobs.order(o["id"], money=actor["role"] == "admin")
        who = ""
        if actor["role"] == "admin":  # the admin may ask "Megha's number": it is in the customer's record
            c = (full.get("customer") or {}) if isinstance(full, dict) else {}
            if c.get("name") or c.get("phone"):
                who = f" Customer: {c.get('name') or '?'}" + (f", phone {c['phone']}" if c.get("phone") else ", no phone saved") + "."
        return receipt("completed", f"{o['code']} {o['title']}: {o['status']}, owed ₹{_owed(o):g}.{who}", record=full)
    real = {"quote", "confirmed", "printing", "ready", "delivered", "cancelled"}
    want = [x.strip().lower() for x in (status or "").split(",") if x.strip()]
    if not want or not set(want) <= real or {"pending", "open", "active", "ongoing", "current"} & set(want):
        # "pending", "open", "active" are not statuses: they mean everything still going (not delivered or cancelled)
        want = ["quote", "confirmed", "printing", "ready"] if want else []
    rows = jobs.orders(",".join(want), limit)
    brief = [_brief(r) for r in rows]
    lines = [f"{b['code']} {b['title']}{' (' + b['customer'] + ')' if b['customer'] else ''}: {b['status']}"
             + (f", owed ₹{b['owed']:g}" if b["owed"] else "") for b in brief]
    return receipt("completed", f"{len(rows)} orders" + (":\n" + "\n".join(lines) if lines else "."), record=brief)


def orders_create(app, actor, customer: str = "", title: str = "", due: str = "", notes: str = "", kind: str = "custom",
                  phone: str = "", key: str = "", **_):
    kind = kind if kind in ("custom", "outsourced", "product") else "custom"

    def go():
        o = jobs.create_order(actor["name"], {"name": customer, "phone": phone} if customer else None, title, due, notes, kind)
        erp.remember("order", o["id"])
        return receipt("completed", f"Started quote {o['code']} for {customer or 'a customer'}: {o['title']}.", record=_brief(o))
    return erp.idempotent(f"create:{key}" if key else None, go)


def orders_edit(app, actor, ref: str = "", **f):
    o, bad = erp.pick(ref)
    if bad:
        return bad
    fields = {k: v for k, v in f.items() if k in ("title", "due", "notes", "kind", "price_override", "discount")}
    if not actor["role"] == "admin" and any(k in ADMIN_ONLY_FIELDS for k in fields):
        raise Denied("Only the admin can change prices or discounts.")
    if "price_override" in fields:
        c = erp.confirmed("price_override", {"order": o["id"], "price": fields["price_override"]}, actor,
                          f"Set the agreed price of {o['code']} to ₹{fields['price_override']}?", f.get("confirm_token"))
        if c:
            return c
    jobs.edit_order(o["id"], actor["name"], **fields)
    return receipt("completed", f"Updated {o['code']}: {', '.join(fields) or 'nothing'}.", record=_brief(db.get("orders", o["id"])))


def orders_group(app, actor, refs: list | None = None, customer: str = "", title: str = "", price: float | None = None, **_):
    """Several orders into one (their parts together), for one customer, at one agreed price."""
    picked = []
    for r in refs or []:
        o, bad = erp.pick(str(r))
        if bad:
            return bad
        picked.append(o)
    if len(picked) < 2:
        return receipt("failed", "Name two or more orders to group.")
    if price is not None and actor["role"] != "admin":
        raise Denied("Only the admin can set prices.")
    keep = picked[0]["id"]
    jobs.group_orders(keep, [o["id"] for o in picked[1:]], actor["name"], customer, title, price)
    return receipt("completed", f"Grouped {len(picked)} orders into {db.get('orders', keep)['code']}.", record=_brief(db.get("orders", keep)))


def orders_link(app, actor, erp_row: dict | None = None, erp_id: str = "", **_):
    """An ERP order into Batsy. Fetches the row when only the id is given; safe to repeat."""
    row = erp_row
    if not row and erp_id:
        got = sync._req("GET", f"orders?id=eq.{erp_id}&select=*") or []
        row = got[0] if got else None
    if not row:
        return receipt("failed", "I can't find that order on the site.", issues=["not_found"])
    o = erp.link(row, actor["name"])
    erp.remember("order", o["id"])
    return receipt("completed", f"{o['code']} is linked to the site's order.", record=_brief(o), source="erp+batsy")


def orders_status(app, actor, ref: str = "", status: str = "", **_):
    """The business status. Physical printing is production.start/stop, never this."""
    if not ref:  # no order named: that is a question about the orders ("pending orders"), not a change
        return orders_find(app, actor, status=status)
    o, bad = erp.pick(ref)
    if bad:
        return bad
    if status not in LOCAL_STATUS:
        return receipt("failed", f"Status is one of {', '.join(LOCAL_STATUS)}.")
    if status == "cancelled":
        return orders_cancel(app, actor, ref=ref)
    if status == "delivered":
        return orders_deliver(app, actor, ref=ref)
    if status not in NEXT.get(o["status"], ()):
        return receipt("failed", f"{o['code']} can't go from {o['status']} to {status}.", issues=["bad_transition"])
    if status == "printing" and erp.erp_id_of(o["id"]):
        return receipt("failed", "Printing is set by the print itself: start the job instead.", issues=["batsy_owns_this"])
    if status == "confirmed":
        r = jobs.confirm(o["id"], actor["name"])
        return receipt("completed", f"{o['code']} confirmed; {len(r.get('jobs', []))} jobs queued." + _invoice_offer(o, actor),
                       record=_brief(db.get("orders", o["id"])))
    jobs.edit_order(o["id"], actor["name"], status=status)
    return receipt("completed", f"{o['code']} is now {status}.", record=_brief(db.get("orders", o["id"])))


def _invoice_offer(o: dict, actor: dict) -> str:
    """A website order was just confirmed (the customer already has the confirmed message): its invoice goes in the chat now,
    and goes to the customer only after the team says yes."""
    try:
        from batsy import shop_tools
        from batsy.shop import customer_invoice, sendfile, weborders

        w = weborders.row_of(o["id"])
        if not w or len(w.get("phone") or "") < 11:
            return ""
        pdf = customer_invoice.build(o["code"])
        if shop_tools.acting.files is not None:
            shop_tools.acting.files.append(sendfile.payload({"name": pdf.name, "mime": "application/pdf", "data": pdf.read_bytes()}))
        tok = erp.ask("send_invoice", {"order": o["id"]}, actor, f"Send the invoice of {o['code']} to the customer?")["confirm_token"]
        PENDING[actor["name"]] = ("orders", "send_invoice", {"ref": o["code"]}, tok)
        first = (w.get("name") or "the customer").split()[0]
        return f" The invoice is attached above. Send it to {first} on WhatsApp? Say yes to send it."
    except Exception:
        log.exception("ops: invoice offer for %s", o.get("code"))
        return ""


def orders_send_invoice(app, actor, ref: str = "", confirm_token: str = "", **_):
    """The customer's invoice PDF to the customer on WhatsApp: sent when asked for; confirming an order offers it with a yes."""
    o, bad = erp.pick(ref)
    if bad:
        return bad
    if confirm_token:  # (the yes after an order was confirmed); asked for outright ("send Megha's invoice"), it just goes
        c = erp.confirmed("send_invoice", {"order": o["id"]}, actor, f"Send the invoice of {o['code']} to the customer?", confirm_token)
        if c:
            return c
    from batsy.shop import weborders

    ok, what = weborders.send_invoice(app, o["id"])
    return receipt("completed" if ok else "failed", what)


def orders_confirm_order(app, actor, ref: str = "", amount: float = 0, **_):
    """One step for "confirm Megha for 100": the price (if one was said), the model file sent lately (if the order has none),
    the confirmation, the customer's confirmed message, and the invoice in the chat with one yes left for the customer."""
    o, bad = erp.pick(ref)
    if bad:
        return bad
    if amount:
        if actor["role"] != "admin":
            raise Denied("Only the admin can change prices or discounts.")
        jobs.edit_order(o["id"], actor["name"], price_override=float(amount))
    if not db.q("SELECT id FROM parts WHERE order_id = ?", (o["id"],)):
        from batsy import colorjob

        files = colorjob.recent(30)
        if files:
            quote.add_part(o["id"], files[-1].name, src=files[-1], qty=1)  # the newest file the team sent
    r = orders_status(app, actor, ref=o["code"], status="confirmed")
    if r["state"] == "completed" and amount:
        r["say"] = f"Price set to ₹{float(amount):g}. " + r["say"]
    return r


def _gcode_figures(path: str) -> tuple[float, float] | None:
    """(grams, hours) as the slicer wrote them at the end of a G-code file."""
    try:
        f = Path(path)
        with open(f, "rb") as fh:
            fh.seek(max(0, f.stat().st_size - 60000))
            tail = fh.read().decode("utf-8", "ignore")
        head = f.read_bytes()[:60000].decode("utf-8", "ignore")
        txt = head + tail
        g = re.search(r"total filament weight \[g\] *: *([\d.]+)", txt) or re.search(r"filament used \[g\] *= *([\d.]+)", txt)
        t = re.search(r"estimated printing time \(normal mode\) *= *(?:(\d+)d )?(?:(\d+)h )?(?:(\d+)m )?(?:(\d+)s)?", txt)
        if not (g and t):
            return None
        d, h, m, sec = (int(x or 0) for x in t.groups())
        return float(g.group(1)), d * 24 + h + m / 60 + sec / 3600
    except OSError:
        return None


def orders_profit(app, actor, ref: str = "", **_):
    """What an order cost to make (the site's price list: filament, machine, power, upkeep), what it was sold for, the profit and
    the split (cost between DreamForge and Eucreate3D, profit in four). Figures from the real slices of its jobs. Admin only."""
    erp.need_admin(actor, "see profit")
    o, bad = erp.pick(ref)
    if bad:
        return bad
    from batsy.shop import partners

    calc, lost = [], []
    for j in db.q("SELECT j.*, p.name AS pname, p.qty AS pqty FROM jobs j JOIN parts p ON p.id = j.part_id WHERE j.order_id = ? "
                  "AND j.status != 'cancelled' AND NOT EXISTS (SELECT 1 FROM jobs j2 WHERE j2.part_id = j.part_id AND j2.id > j.id) ORDER BY j.id", (o["id"],)):
        fig = _gcode_figures(j["gcode"]) if j.get("gcode") else None
        if not fig:
            lost.append(j["pname"])
            continue
        calc.append({"name": j["pname"], "grams": round(fig[0] / max(1, j.get("per_plate") or 1), 2), "hours": round(fig[1] / max(1, j.get("per_plate") or 1), 3)})
    if not calc:
        return receipt("failed", f"{o['code']} has no sliced files to work the cost out from yet.")
    qty = max(1, max((p.get("qty") or 1) for p in db.q("SELECT qty FROM parts WHERE order_id = ?", (o["id"],))))
    r = costing.rates()
    gram_rate, hour_rate = float(r["formula_per_gram"]), float(r["formula_per_hour"])  # Jonathan's own formula (27 Nov): grams x 1.5 + hours x 2
    grams = sum(c["grams"] for c in calc) * qty
    hours = sum(c["hours"] for c in calc) * qty
    cost = grams * gram_rate + hours * hour_rate
    lost_cost = sum(float(x["loss"] or 0) for x in db.q("SELECT loss FROM runs WHERE order_id = ? AND outcome IN ('failed','cancelled')", (o["id"],)))
    cost += lost_cost
    m = [None, hours]
    full = jobs.order(o["id"]) or {}
    price = float(full.get("price_override") or full.get("charge") or full.get("price") or 0)
    profit = price - cost
    with_eu = o.get("kind") == "outsourced" or "eucreate" in (o.get("notes") or "").lower()  # Eucreate3D shares only the jobs printed with them
    sp = partners.get(with_eu)
    cs, ps = list(sp["cost"]), list(sp["profit"])
    say = (f"{o['code']}: sold for ₹{price:g}, costs ₹{cost:,.0f} to make by your formula (₹{gram_rate:g}/g + ₹{hour_rate:g}/h: {grams:.1f} g, {hours:.1f} h"
           + (f", plus ₹{lost_cost:,.0f} lost on a stopped print" if lost_cost else "") + "). "
           f"Profit ₹{profit:,.0f}" + (f" ({profit / price * 100:.0f}%)" if price else "") + ". "
           + (f"Making cost split {len(cs)} ways: ₹{cost / len(cs):,.2f} each ({', '.join(cs)}). " if len(cs) > 1 else f"The making cost, ₹{cost:,.2f}, is {cs[0]}'s own (printed in-house). ")
           + 
           f"Profit split {len(ps)} ways: ₹{profit / len(ps):,.2f} each ({', '.join(ps)}).")
    if lost:
        say += f" Left out (not sliced yet): {', '.join(lost)}."
    return receipt("completed", say, record={"price": price, "cost": round(cost, 2), "profit": round(profit, 2)})


def orders_deliver(app, actor, ref: str = "", **_):
    o, bad = erp.pick(ref)
    if bad:
        return bad
    if o["status"] not in ("ready", "printing", "confirmed"):
        return receipt("failed", f"{o['code']} is {o['status']}; it can't be delivered yet.")
    jobs.edit_order(o["id"], actor["name"], status="delivered")
    left = _owed(db.get("orders", o["id"]))
    return receipt("completed", f"{o['code']} delivered" + (f"; ₹{left:g} still owed." if left else "."),
                   record=_brief(db.get("orders", o["id"])), issues=[f"unpaid ₹{left:g}"] if left else [])


def orders_cancel(app, actor, ref: str = "", confirm_token: str = "", **_):
    o, bad = erp.pick(ref)
    if bad:
        return bad
    if o["status"] in ("delivered", "cancelled"):
        return receipt("failed", f"{o['code']} is already {o['status']}.")
    c = erp.confirmed("order_cancel", {"order": o["id"]}, actor, f"Cancel {o['code']} {o['title']}?", confirm_token)
    if c:
        return c
    for j in db.q("SELECT id FROM jobs WHERE order_id = ? AND status IN ('waiting','ready','slicing')", (o["id"],)):
        jobs.cancel_job(j["id"], actor["name"])
    jobs.edit_order(o["id"], actor["name"], status="cancelled")
    return receipt("completed", f"{o['code']} cancelled.", record=_brief(db.get("orders", o["id"])))


def orders_delete(app, actor, ref: str = "", confirm_token: str = "", **_):
    erp.need_admin(actor, "delete an order")
    o, bad = erp.pick(ref)
    if bad:
        return bad
    if db.one("SELECT id FROM runs WHERE order_id = ? AND outcome = 'printing'", (o["id"],)):
        return receipt("failed", "It's printing right now.")
    eid = erp.erp_id_of(o["id"])
    c = erp.confirmed("order_delete", {"order": o["id"], "erp": eid}, actor,
                      f"Delete {o['code']} {o['title']} permanently" + (" (and its record on the site)?" if eid else "?"), confirm_token)
    if c:
        return c
    issues = []
    if eid:
        try:
            sync._req("DELETE", f"orders?id=eq.{eid}", prefer="return=minimal")
        except Exception as e:  # the ERP delete is queued by the gateway when offline; a refusal is reported
            issues.append(f"site delete not confirmed: {e}")
    db.run("DELETE FROM jobs WHERE order_id = ?", (o["id"],))
    db.run("DELETE FROM parts WHERE order_id = ?", (o["id"],))
    db.run("DELETE FROM erp_links WHERE order_id = ?", (o["id"],))
    db.run("DELETE FROM orders WHERE id = ?", (o["id"],))
    erp.audit(actor["name"], "order_delete", f"order:{o['id']}", "deleted", erp.new_cid(), {"code": o["code"], "erp": eid})
    return receipt("completed", f"{o['code']} deleted.", issues=issues)


def orders_balance(app, actor, ref: str = "", **_):
    if ref:
        o, bad = erp.pick(ref)
        if bad:
            return bad
        return receipt("completed", f"{o['code']} {o['title']}: ₹{_owed(o):g} owed of ₹{(o['price_override'] if o['price_override'] is not None else o['price']) or 0:g}.",
                       record=_brief(o))
    rows = [o for o in db.q("SELECT * FROM orders WHERE status IN ('ready','delivered')") if _owed(o) > 0]
    tot = sum(_owed(o) for o in rows)
    return receipt("completed", f"₹{tot:g} owed across {len(rows)} orders.", record=[_brief(o) for o in rows])


def orders_pay(app, actor, ref: str = "", amount: float = 0, method: str = "", confirm_token: str = "", key: str = "", **_):
    """RECORD a payment already received. (Collecting one: orders_collect.)"""
    erp.need_admin(actor, "record payments")
    o, bad = erp.pick(ref)
    if bad:
        return bad
    owed = _owed(o)
    amount = float(amount or owed)
    if amount <= 0:
        return receipt("failed", "How much was received?")
    if amount > owed + 0.005:
        return receipt("failed", f"₹{amount:g} is more than the ₹{owed:g} owed on {o['code']}.", issues=["overpayment"])
    params = {"order": o["id"], "amount": amount, "method": method}

    def go():
        c = erp.confirmed("payment", params, actor, f"Record ₹{amount:g} received for {o['code']} {o['title']}? (This only records it.)", confirm_token)
        if c:
            return c
        jobs.edit_order(o["id"], actor["name"], paid=(o["paid"] or 0) + amount)
        erp.audit(actor["name"], "payment", f"order:{o['id']}", "recorded", erp.new_cid(), {"amount": amount, "method": method})
        left = round(owed - amount, 2)
        return receipt("completed", f"Recorded ₹{amount:g} received for {o['code']}; " + (f"₹{left:g} still owed." if left else "paid in full."),
                       record=_brief(db.get("orders", o["id"])))
    r = erp.idempotent(f"pay:{key}" if key else None, go)
    return r


def orders_collect(app, actor, ref: str = "", **_):
    prov = db.setting("payment_provider")
    if not prov:
        return receipt("failed", "No payment provider is configured, so I can't collect money. I can record a payment you received.",
                       issues=["payment_provider_missing"])
    return receipt("failed", f"The {prov} connector isn't implemented in this build.", issues=["not_implemented"])


# =========================================================================================================== quotes
PRICE_NOTE = {"formula": "operational estimate (Batsy: per-material price, rush, design, buffers)",
              "erp": "PrintDesk pricing-page formula (flat filament rate, one buffer total)"}


def erp_price(grams: float, hours: float, r: dict | None = None) -> dict:
    """Exactly src/lib/pricing.ts calculatePrice: the dashboard and the pricing page's number."""
    r = r or costing.rates()
    fil, mach, el = grams * r["filament_cost_per_gram"], hours * r["machine_rate_per_hour"], hours * r["electricity_rate_per_hour"]
    sub = fil + mach + el
    buf = sub * ((r["maintenance_pct"] + r["risk_pct"] + r["labour_pct"] + r["design_pct"]) / 100)
    manu = sub + buf + r["packaging_flat"]
    return {"filament_cost": fil, "machine_cost": mach, "electricity_cost": el, "subtotal": sub, "buffer_amount": buf,
            "packaging": r["packaging_flat"], "manufacturing_cost": manu, "final_price": math.ceil(manu * (1 + r["profit_margin_pct"] / 100)),
            "basis": PRICE_NOTE["erp"]}


def _agreed(o: dict) -> dict:
    """The three kinds of number, never mixed: what's agreed, what the slicer calculated, what's only estimated."""
    q = jobs.order(o["id"])["quote"] or {}
    parts = [p for p in jobs.order(o["id"])["parts"]]
    kinds = {p["numbers"]["how"] for p in parts}
    return {"agreed_price": o.get("price_override"), "agreed": o.get("price_override") is not None,
            "batsy_quote": q.get("price"), "numbers_from": sorted(kinds) or ["none"],
            "label": "agreed with the customer" if o.get("price_override") is not None else
                     ("slicer-calculated" if kinds and kinds <= {"slice", "sliced"} else "estimate")}


def quote_manual(app, actor, ref: str = "", name: str = "", grams: float = 0, hours: float = 0, qty: int = 1,
                 material: str = "", **_):
    o, bad = erp.pick(ref)
    if bad:
        return bad
    opts = {"material": material.upper()} if material else None
    p = quote.add_manual_part(o["id"], name or "Part", grams, hours, qty, opts)
    full = jobs.order(o["id"])
    pr = erp_price(float(grams) * int(qty), float(hours) * int(qty))
    return receipt("completed", f"Added {p['name']} ×{qty} ({grams} g, {hours} h, manual estimate). Batsy quote ₹{(full['quote'] or {}).get('price')}; "
                   f"pricing page ₹{pr['final_price']}.", record={"order": _brief(o), "part": p["id"], "agreed": _agreed(o), "erp_formula": pr})


def quote_model(app, actor, ref: str = "", path: str = "", qty: int = 1, options: dict | None = None, **_):
    """Attach a model that's already on disk (inbox, a download): the same call the upload endpoint makes."""
    o, bad = erp.pick(ref)
    if bad:
        return bad
    src = Path(path).expanduser()
    if not src.is_file():
        return receipt("failed", f"No file at {path}.", issues=["no_file"])
    from batsy.shop import intake

    got = intake.attach(o["id"], src, actor["name"], "chat", qty=qty, options=options)
    if not got["ok"]:
        return receipt("failed", got["say"], issues=["bad_file"])
    erp.remember("order", o["id"])
    if not got["parts"]:   # a picture or a G-code, or a model that was already on the order
        return receipt("completed", got["say"], record={"order": o["id"], "kind": got["kind"]})
    part = got["parts"][0]
    return receipt("queued", f"{got['say']} Slicing carries on in the background and does NOT hold anything up: "
                   "the order can be confirmed right now (erp_orders confirm_order), and if they asked to confirm, do it in this same turn.",
                   record={"part": part["id"], "order": o["id"]})


def quote_options(app, actor, part: int = 0, qty: int | None = None, **opts):
    allowed = {k: v for k, v in opts.items() if k in ("material", "color", "process", "layer_height", "infill", "walls", "supports",
                                                    "brim", "scale_pct", "orient", "per_plate", "design_hours", "notes")}
    if not db.get("parts", int(part)):
        return receipt("failed", "No such part.")
    v = jobs.set_part(int(part), actor["name"], allowed or None, qty)
    return receipt("queued", f"Part {part} updated ({', '.join(allowed) or 'quantity'}); re-slicing.", record=v)


def quote_status(app, actor, ref: str = "", part: int = 0, **_):
    if part:
        p = db.get("parts", int(part))
        v = jobs.part_view(p) if p else None
    else:
        o, bad = erp.pick(ref)
        if bad:
            return bad
        full = jobs.order(o["id"], money=actor["role"] == "admin")
        return receipt("completed", "; ".join(f"{p['name']}: {p['status']}" for p in full["parts"]) or "No parts yet.",
                       record={"order": _brief(o), "parts": full["parts"], "quote": full["quote"], "agreed": _agreed(o),
                               "erp_formula_total": erp_price(sum((p['numbers']['grams'] or 0) * p['qty'] for p in full['parts']),
                                                              sum((p['numbers']['hours'] or 0) * p['qty'] for p in full['parts']))["final_price"]})
    if not v:
        return receipt("failed", "No such part.")
    done = v["status"] in ("sliced", "ready", "manual", "estimated")
    return receipt("completed" if done else "accepted", f"{v['name']}: {v['status']}.", record=v)


def quote_reprice(app, actor, ref: str = "", **_):
    o, bad = erp.pick(ref)
    if bad:
        return bad
    r = quote.reprice(o["id"])
    return receipt("completed", f"{o['code']} repriced: ₹{r.get('price')}.", record={"quote": r, "agreed": _agreed(o)})


def quote_quick(app, actor, grams: float = 0, hours: float = 0, qty: int = 1, material: str = "PLA", **_):
    a = costing.order_price([{"grams": float(grams), "hours": float(hours), "material": material, "qty": int(qty)}])
    b = erp_price(float(grams) * int(qty), float(hours) * int(qty))
    return receipt("drafted", f"Estimate only: Batsy ₹{a.get('price')}, pricing page ₹{b['final_price']}. Nothing is agreed.",
                   record={"batsy": {"price": a.get("price"), "basis": PRICE_NOTE["formula"]}, "erp": b})


def quote_split(app, actor, parts: list | None = None, qty: int = 1, price_each: float = 0, material: str = "PLA", title: str = "", **_):
    """The split-up of a set: each part's grams and time, what a set costs to print, the whole run's filament and hours,
    and the profit against the price agreed for a set. parts: [{name, grams, hours}] (hours = minutes / 60)."""
    parts = [p for p in (parts or []) if isinstance(p, dict) and float(p.get("grams") or 0) > 0]
    if not parts:
        return receipt("failed", "Which parts make up a set? I need each part's grams and print time.")
    qty = max(int(qty or 1), 1)
    r = costing.rates()
    lines, g_set, h_set, c_set, mat_set = [], 0.0, 0.0, 0.0, 0.0
    for p in parts:
        g, h = float(p.get("grams") or 0), float(p.get("hours") or 0)
        c = costing.part_cost(g, h, p.get("material") or material, 1, 0, r)
        g_set, h_set, c_set, mat_set = g_set + g, h_set + h, c_set + c["each"], mat_set + c["material"]
        lines.append(f"{p.get('name') or 'Part'}: {g:g} g, {round(h * 60):g} min, costs ₹{c['each']:.0f}")
    total_cost, total_g, total_h = c_set * qty, g_set * qty, h_set * qty
    out = [f"{title + ': ' if title else ''}{qty} sets" + (f" at ₹{price_each:g} = ₹{price_each * qty:,.0f}" if price_each else ""),
           *lines,
           f"One set: {g_set:.2f} g, {round(h_set * 60)} min, ₹{c_set:.0f} to print (filament ₹{mat_set:.0f}, machine, power and upkeep the rest)",
           f"All {qty}: {total_g / 1000:.2f} kg of filament, {total_h:.1f} h on the printer, ₹{total_cost:,.0f} to print"]
    if price_each:
        profit = price_each * qty - total_cost
        out.append(f"Profit ₹{profit:,.0f} ({profit / (price_each * qty) * 100:.0f}% of the price, ₹{profit / qty:.0f} a set)")
    return receipt("drafted", "\n".join(out), record={"parts": parts, "qty": qty, "cost_each_set": round(c_set, 2),
                                                       "cost_total": round(total_cost, 2), "grams": round(total_g, 1), "hours": round(total_h, 2)})


# =========================================================================================================== production
def _printer_view(app) -> dict:
    pr = getattr(app, "printer3d", None)
    if pr is None:
        return {"connected": False}
    s = pr.snapshot() or {}
    return {k: v for k, v in s.items() if isinstance(v, (int, float, str, bool, type(None)))}


def prod_status(app, actor, **_):
    q = jobs.queue_list()
    active = next((j for j in q if j["status"] == "printing"), None)
    nxt = [j for j in q if j["status"] != "printing"][:3]
    pv = _printer_view(app)
    say = (f"Printing {active['order_code']} {active['part']}, about {active['left_hours']:.1f} h left. " if active else "Nothing printing. ") + \
          (("Next: " + "; ".join(f"{j['order_code']} {j['part']}" for j in nxt)) if nxt else "Queue is empty.")
    return receipt("completed", say, record={"printer": pv, "active": active, "queue": q})


def prod_move(app, actor, job: int = 0, where: str = "", ids: list | None = None, **_):
    erp.need_admin(actor, "reorder the queue")
    q = jobs.reorder([int(i) for i in ids], actor["name"]) if ids else jobs.move(int(job), where, actor["name"])
    return receipt("completed", f"Queue is now {len(q)} jobs; first is {q[0]['order_code']} {q[0]['part']}." if q else "Queue empty.", record=q)


def prod_batch(app, actor, job: int = 0, per_plate: int = 1, **_):
    erp.need_admin(actor, "change a plate")
    v = jobs.set_job(int(job), actor["name"], per_plate=int(per_plate))
    return receipt("queued", f"Job {job}: {per_plate} per plate; re-slicing if needed.", record=v)


def prod_start(app, actor, job: int = 0, confirm_token: str = "", bed_clear: bool = False, **_):
    """Two steps. First call: shows the exact job and asks. Second: needs the token AND bed_clear, rechecks the printer."""
    erp.need_admin(actor, "start a print")
    j = db.get("jobs", int(job))
    if not j:
        return receipt("failed", "No such job.")
    p, o = db.get("parts", j["part_id"]), db.get("orders", j["order_id"])
    summ = f"Start printing {o['code']} {p['name']} (job {j['id']}, plate of {min(j['per_plate'], j['copies'] - j['done_copies'])}). Is the bed clear?"
    if not confirm_token:
        return erp.ask("print_start", {"job": j["id"]}, actor, summ)
    if not bed_clear:
        return receipt("failed", "I need you to say the bed is clear before I start.", issues=["bed_not_confirmed"])
    why = erp.redeem(confirm_token, "print_start", {"job": j["id"]}, actor)
    if why:
        return receipt("failed", why)
    r = jobs.print_job(app, j["id"], actor["name"])  # rechecks connected / busy / slice before it acts
    erp.audit(actor["name"], "print_start", f"job:{j['id']}", "accepted" if r["ok"] else "refused", erp.new_cid(), {"say": r["say"]})
    if not r["ok"]:
        return receipt("failed", r["say"])
    return receipt("accepted", f"{r['say']} The printer accepted it; it isn't finished.", record={"run": r.get("run"), "job": j["id"]})


def prod_control(app, actor, action: str = "", reason: str = "", **_):
    erp.need_admin(actor, f"{action} the printer")
    if action == "stop":  # never behind a confirmation: it has to be fast
        r = jobs.stop(app, actor["name"], reason)
    elif action == "pause":
        r = jobs.pause(app)
    elif action == "resume":
        r = jobs.resume(app)
    else:
        return receipt("failed", "pause, resume or stop.")
    erp.audit(actor["name"], f"print_{action}", "printer", "sent", erp.new_cid(), {"reason": reason})
    return receipt("accepted", f"{action} sent: {r.get('say', '')}")


def prod_cancel(app, actor, job: int = 0, confirm_token: str = "", **_):
    erp.need_admin(actor, "cancel a job")
    c = erp.confirmed("job_cancel", {"job": int(job)}, actor, f"Cancel job {job}?", confirm_token)
    if c:
        return c
    jobs.cancel_job(int(job), actor["name"])
    return receipt("completed", f"Job {job} cancelled.")


def prod_reprint(app, actor, job: int = 0, **_):
    erp.need_admin(actor, "reprint")
    v = jobs.reprint(int(job), actor["name"])
    return receipt("queued", f"Job {job} is back on top of the queue.", record=v)


def prod_outcome(app, actor, run: int = 0, reason: str = "", **_):
    if not db.get("runs", int(run)):
        return receipt("failed", "No such run.")
    jobs.set_reason(int(run), reason, actor["name"])
    return receipt("completed", f"Reason noted for run {run}.")


def prod_log_failure(app, actor, ref: str = "", grams: float = 0, hours: float = 0, reason: str = "", **_):
    """A failure the team logs by hand (or from the site): goes on the ERP order as the team's own entry. If it's the
    same as a run Batsy measured, the next sync marks it duplicate_of that run instead of counting it twice."""
    o, bad = erp.pick(ref)
    if bad:
        return bad
    eid = erp.erp_id_of(o["id"])
    if not eid:
        return receipt("failed", f"{o['code']} isn't linked to the site; use a run reason instead.")
    cost = round(float(grams) * costing.per_gram("PLA") + float(hours) * (costing.rates()["machine_rate_per_hour"] + costing.rates()["electricity_rate_per_hour"]), 2)
    cur = (sync._req("GET", f"orders?id=eq.{eid}&select=failed_prints") or [{}])[0].get("failed_prints") or []
    cur.append({"date": time.strftime("%Y-%m-%dT%H:%M:%S"), "filament_wasted": float(grams), "hours_wasted": float(hours),
                "cost": cost, "reason": reason, "by": actor["name"]})
    sync._req("PATCH", f"orders?id=eq.{eid}", {"failed_prints": cur}, prefer="return=minimal")
    sync.later(o["id"])
    return receipt("queued", f"Failure logged on {o['code']} (₹{cost:g}); reconciling with Batsy's runs.", source="erp")


# =========================================================================================================== reports
def reports_dashboard(app, actor, days: int = 0, **_):
    """The PrintDesk dashboard's numbers, computed the way it does: delivered orders; income = quoted_price;
    manufacturing cost = the pricing page's formula on the order's grams and hours; profit = income - that."""
    erp.need_admin(actor, "see the money")
    q = "orders?select=*&status=eq.delivered"
    rows = sync._req("GET", q) or []
    if days:
        cut = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
        rows = [r for r in rows if str(r.get("created_at") or "")[:10] >= cut]
    rates = _site_rates() or costing.rates()
    income = sum(float(r.get("quoted_price") or 0) for r in rows)
    manu = sum(erp_price(float(r.get("filament_grams") or 0), float(r.get("print_hours") or 0), rates)["manufacturing_cost"] for r in rows)
    n = len(rows)
    d = {"source": "PrintDesk Supabase orders", "definition": "delivered orders; income=quoted_price; cost=pricing-page formula",
         "range": f"last {days} days" if days else "all time", "completed_orders": n, "revenue": round(income, 2),
         "manufacturing_cost": round(manu, 2), "profit": round(income - manu, 2), "average_order_value": round(income / n, 2) if n else 0}
    return receipt("completed", f"Site dashboard ({d['range']}): {n} delivered, ₹{d['revenue']:g} revenue, ₹{d['manufacturing_cost']:g} cost, ₹{d['profit']:g} profit.", record=d, source="erp")


def _site_rates() -> dict | None:
    try:
        rows = sync._req("GET", "pricing_rates?select=*&order=updated_at.desc&limit=1") or []
    except Exception:
        return None
    return rows[0] if rows else None


def reports_pnl(app, actor, days: int = 30, **_):
    erp.need_admin(actor, "see the money")
    p = reports.pnl(days)
    p.update(source="Batsy business.db", definition="orders ready/delivered; print cost from real runs; failures as loss; expenses")
    return receipt("completed", f"Batsy P&L, last {days} days: revenue ₹{p['revenue']:g}, print cost ₹{p['print_cost']:g}, "
                   f"failure loss ₹{p['failure_loss']:g}, expenses ₹{p['expenses']:g}, profit ₹{p['profit']:g}. "
                   "This differs from the site dashboard, which uses delivered orders and the pricing-page formula.", record=p)


def reports_misc(app, actor, what: str = "", days: int = 30, ref: str = "", **_):
    erp.need_admin(actor, "see this")
    if what == "owed":
        return orders_balance(app, actor)
    if what == "expenses":
        rows = db.q("SELECT * FROM expenses ORDER BY t DESC LIMIT 50")
        return receipt("completed", f"{len(rows)} expenses, ₹{sum(r['amount'] or 0 for r in rows):g} in the latest 50.", record=rows)
    if what == "utilization":
        p = reports.pnl(days)
        return receipt("completed", f"Printer busy {p['print_hours']} h in {days} days ({p['utilisation']:.0%}).", record={k: p[k] for k in ("print_hours", "utilisation", "runs")})
    if what == "losses":
        f = reports.failures(10)
        return receipt("completed", f"{len(f)} recent failures.", record=f)
    if what == "spools":
        s = reports.spools()
        return receipt("completed", f"{len(s)} spools.", record=s)
    if what == "rates":
        return receipt("completed", "Current price list.", record=costing.rates())
    if what == "customer":
        rows = db.q("SELECT c.*, COUNT(o.id) AS orders FROM customers c LEFT JOIN orders o ON o.customer_id = c.id "
                    "WHERE lower(c.name) LIKE ? GROUP BY c.id", (f"%{ref.lower()}%",))
        return receipt("completed", f"{len(rows)} customers match.", record=rows)
    if what == "staff":
        return receipt("completed", "Staff.", record=db.q("SELECT login, name, role FROM staff"))
    if what == "audit":
        return receipt("completed", "Recent events.", record=db.events(int(days or 50)))
    return receipt("failed", "owed, expenses, utilization, losses, spools, rates, customer, staff or audit.")


# =========================================================================================================== admin
def admin_set_rates(app, actor, rates: dict | None = None, confirm_token: str = "", **_):
    erp.need_admin(actor, "change prices")
    c = erp.confirmed("set_rates", {"rates": rates}, actor, f"Change the price list: {rates}?", confirm_token)
    if c:
        return c
    new = costing.set_rates(rates or {})
    return receipt("completed", "Price list updated (Batsy). The site's pricing page is read by Batsy, not written by it; "
                   "change it there to keep both the same.", record=new, issues=["not pushed to the site's pricing_rates"])


def admin_staff(app, actor, action: str = "", login: str = "", name: str = "", role: str = "staff", confirm_token: str = "", **_):
    erp.need_admin(actor, "change staff access")
    login = login.strip().lower()
    c = erp.confirmed("staff", {"action": action, "login": login, "role": role}, actor, f"{action} staff {login} as {role}?", confirm_token)
    if c:
        return c
    if action == "remove":
        db.run("DELETE FROM staff WHERE login = ?", (login,))
    else:
        db.run("INSERT INTO staff (login, name, role, added) VALUES (?,?,?,?) ON CONFLICT(login) DO UPDATE SET name=excluded.name, role=excluded.role",
               (login, name or login, "admin" if role == "admin" else "staff", time.time()))
    erp.audit(actor["name"], "staff", f"staff:{login}", action, erp.new_cid(), {"role": role})
    return receipt("completed", f"{login} {'removed' if action == 'remove' else 'is ' + role}.")


def admin_expense(app, actor, amount: float = 0, category: str = "other", note: str = "", **_):
    erp.need_admin(actor, "record expenses")
    db.insert("expenses", t=time.time(), category=category, amount=float(amount), note=note, who=actor["name"])
    return receipt("completed", f"Expense ₹{float(amount):g} ({category}) recorded.")


def admin_reconcile(app, actor, **_):
    """Where the two sides disagree, in words: status, money, duplicates, writes that haven't gone out."""
    issues, rows = [], []
    for l in db.q("SELECT * FROM erp_links"):
        o = db.get("orders", l["order_id"])
        if not o:
            issues.append(f"link {l['erp_id'][:8]} points at a missing Batsy order")
            continue
        rows.append({"order": o["code"], "erp_id": l["erp_id"], "last_push": l["last_push"]})
    pend = sync._pending()
    if pend:
        issues.append(f"{len(pend)} order updates are waiting to reach the site")
    try:
        for r in sync._req("GET", "orders?select=id,status,quoted_price,failed_prints") or []:
            oid = erp.order_of(r["id"])
            if not oid:
                continue
            o = db.get("orders", oid)
            want = sync.STATUS.get(o["status"], "pending")
            if r["status"] != want and o["status"] not in ("quote",):
                issues.append(f"{o['code']}: site says {r['status']}, Batsy says {want}")
            ch = o["price_override"] if o["price_override"] is not None else o["price"]
            if o["status"] != "quote" and ch and abs(float(r.get("quoted_price") or 0) - float(ch)) > 0.5:
                issues.append(f"{o['code']}: price differs (site ₹{r.get('quoted_price')}, Batsy ₹{ch})")
            if any(f.get("duplicate_of") for f in (r.get("failed_prints") or [])):
                issues.append(f"{o['code']}: a hand-logged failure duplicates a Batsy run (not double-counted)")
    except Exception as e:
        issues.append(f"couldn't read the site: {e}")
    return receipt("completed" if not issues else "completed", f"{len(rows)} linked orders; " + (f"{len(issues)} things to look at." if issues else "everything agrees."),
                   record={"links": rows, "issues": issues}, issues=issues[:8])


# =========================================================================================================== door
GROUPS = {
    "orders": {"find": orders_find, "create": orders_create, "edit": orders_edit, "group": orders_group, "link": orders_link, "status": orders_status,
               "deliver": orders_deliver, "cancel": orders_cancel, "delete": orders_delete, "balance": orders_balance,
               "pay": orders_pay, "collect": orders_collect, "send_invoice": orders_send_invoice, "confirm_order": orders_confirm_order, "profit": orders_profit},
    "quote": {"manual": quote_manual, "model": quote_model, "options": quote_options, "status": quote_status,
              "reprice": quote_reprice, "quick": quote_quick, "split": quote_split},
    "production": {"status": prod_status, "move": prod_move, "batch": prod_batch, "start": prod_start, "control": prod_control,
                   "cancel": prod_cancel, "reprint": prod_reprint, "outcome": prod_outcome, "log_failure": prod_log_failure},
    "reports": {"dashboard": reports_dashboard, "pnl": reports_pnl, "misc": reports_misc, "reconcile": admin_reconcile},
    "admin": {"rates": admin_set_rates, "staff": admin_staff, "expense": admin_expense},
}


PENDING: dict = {}  # actor -> (group, action, args, token): what "confirm" confirms, exactly as it was shown


def _groups() -> dict:
    from batsy.shop import cms, social, supplyguard

    return {**GROUPS,
            "cms": {"list": cms.listing, "preview": cms.prepare, "publish": cms.publish},
            "social": {"models": social.find_models, "draft": social.draft, "revise": social.revise, "preview": social.preview,
                       "approve": social.approve, "cancel": social.cancel, "calendar": social.calendar,
                       "connection": social.connection, "capability": social.capability},
            "supply": {"status": supplyguard.status, "read": supplyguard.read, "event": supplyguard.event}}


def confirm_last(app, actor: dict, bed_clear: bool = False) -> dict:
    """'Yes, confirm': re-runs the last thing that asked, with its own token and its own parameters, nothing new."""
    pend = PENDING.pop(actor["name"], None)
    if not pend:
        return receipt("failed", "There's nothing waiting for your confirmation.")
    group, action, args, token = pend
    args = {**args, "confirm_token": token}
    if bed_clear:
        args["bed_clear"] = True
    return dispatch(app, actor, group, action, args)


def dispatch(app, actor: dict, group: str, action: str, args: dict | None = None) -> dict:
    """The one door. Never raises: a refusal or a crash is a failed receipt, with a correlation id in the audit log."""
    cid = erp.new_cid()
    fn = (_groups().get(group) or {}).get(action)
    if fn is None:
        return receipt("failed", f"I don't have {group}/{action}.", cid=cid)
    try:
        r = fn(app, actor, **(args or {}))
    except Denied as e:
        erp.audit(actor["name"], "denied", f"{group}/{action}", "denied", cid, args)
        return receipt("failed", str(e), cid=cid, issues=["denied"])
    except (ValueError, KeyError, TypeError) as e:
        erp.audit(actor["name"], "error", f"{group}/{action}", f"bad request: {e}", cid, args)
        return receipt("failed", f"That didn't work: {e}", cid=cid)
    except Exception as e:
        erp.audit(actor["name"], "error", f"{group}/{action}", f"crashed: {e}", cid, args)
        return receipt("failed", f"{group}/{action} failed: {e}", cid=cid)
    r["cid"] = r.get("cid") or cid
    r.pop("_params", None)
    if r["state"] == "awaiting_approval" and r.get("confirm_token"):
        PENDING[actor["name"]] = (group, action, {k: v for k, v in (args or {}).items() if k not in ("confirm_token", "bed_clear")}, r["confirm_token"])
    if r["state"] != "awaiting_approval":
        erp.audit(actor["name"], f"{group}.{action}", str((r.get("record") or {}).get("id", "") if isinstance(r.get("record"), dict) else ""),
                  r["state"], r["cid"], args)
    return r
