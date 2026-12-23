"""Internal invoice: what a job costs to make, what it was sold for, and who gets what. Not for the customer.

The team's rule (Jonathan, 17 Dec 2026): the making cost is split in 2 between DreamForge and its partner Eucreate3D, and
the profit is split in 4: Jonathan, Rehaan, Karan and Eucreate3D, a quarter each. A PDF with the DreamForge logo.

  build(order_code)   -> Path to the PDF (shop/files/invoices/INT-<order>-<n>.pdf), made from the order in the books and the
                         P1S slices of its colour 3MF files (colorjob), so nothing is typed in by hand
"""
import html
import json
import logging
import re
import time
from pathlib import Path

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.invoice")
LOGO = DATA_DIR / "shop" / "assets" / "dreamforge_logo.svg"
OUT = DATA_DIR / "shop" / "files" / "invoices"


def _rs(x: float) -> str:
    return f"₹{x:,.2f}".replace(".00", "") if abs(x - round(x)) < 0.005 else f"₹{x:,.2f}"


def _find_order(code: str) -> dict:
    from batsy.shop import jobs

    for o in jobs.orders("", 200):
        if code.lower() in (o.get("code", "").lower(), str(o.get("id"))) or code.lower() in (o.get("notes") or "").lower() or \
                code.lower() in ((o.get("customer") or {}).get("name") or "").lower():
            return o
    raise ValueError(f"I can't find an order for '{code}'.")


def numbers(order: dict) -> dict:
    """The job's figures: per part (from the P1S slice), the cost, the price and the split."""
    from batsy import colorjob
    from batsy.shop import ops

    parts_db = order.get("parts") or []
    qty = max((p.get("qty") or 1) for p in parts_db) if parts_db else 1
    files = {}
    for f in colorjob.recent(24 * 90 * 60):
        files.setdefault(f.name.replace(" (1)", "").lower(), f)
    rows, calc, skipped = [], [], []
    for p in parts_db:
        want = (p.get("name") or "").lower()
        f = next((v for k, v in files.items() if want and want.replace(" ", "_") in k.replace(" ", "_")), None)
        if not f:
            log.info("invoice: no 3MF for the order's part %r: left out", p.get("name"))
            skipped.append(p.get("name"))
            continue
        a = colorjob.analyze(f)
        fits = colorjob.fit_copies(colorjob.parse(f)["parts"])[0]
        per = max(1, min(fits, 12, qty))
        r = colorjob.slice(f, quantity=qty, per_plate=per, label=f"x{per}")  # (cached: no second slice)
        grams, hours = r["grams"] / per, r["hours"] / per
        rows.append({"name": p["name"], "file": f.name, "colours": [(c["name"], c["color"]) for c in a["parts"]], "size": a["size_mm"],
                     "per_plate": per, "plate_time": r.get("time"), "plate_grams": r["grams"], "min_each": hours * 60, "grams_each": grams,
                     "changes": r.get("changes"), "plates": -(-qty // per), "qty": qty, "triangles": a["triangles"]})
        calc.append({"name": p["name"], "grams": round(grams, 2), "hours": round(hours, 3)})
    if not rows:
        raise ValueError("I don't have the 3MF files for this order (send them in the group).")
    qty = max(r_["qty"] for r_ in rows)
    res = ops.dispatch(None, {"name": "Jonathan", "role": "admin"}, "quote", "split", {"parts": calc, "qty": qty})
    from batsy.shop import erp

    txt = erp.spoken(res)[0]
    per_part_cost = {}
    for r_ in rows:
        m = re.search(rf"{re.escape(r_['name'])}: [\d.]+ g, \d+ min, costs ₹([\d,.]+)", txt)
        per_part_cost[r_["name"]] = float(m.group(1).replace(",", "")) if m else 0.0
    m = re.search(r"One set: ([\d.]+) g, (\d+) min, ₹([\d,.]+) to print \(filament ₹([\d,.]+)", txt)
    m2 = re.search(r"All \d+: ([\d.]+) kg of filament, ([\d.]+) h on the printer, ₹([\d,.]+) to print", txt)
    if not (m and m2):
        raise ValueError("the quote calculator's answer wasn't what I expected: " + txt[:200])
    set_cost, set_fil = float(m.group(3).replace(",", "")), float(m.group(4).replace(",", ""))
    total_cost = float(m2.group(3).replace(",", ""))
    price = float(order.get("price_override") or order.get("charge") or order.get("price") or 0)
    profit = price - total_cost
    return {"rows": rows, "qty": qty, "per_part_cost": per_part_cost, "set_grams": float(m.group(1)), "set_min": int(m.group(2)), "set_cost": set_cost,
            "set_filament": set_fil, "kg": float(m2.group(1)), "hours": float(m2.group(2)), "total_cost": total_cost, "price": price,
            "profit": profit, "margin": (profit / price * 100) if price else 0.0, "cost_each": total_cost / 2, "profit_each": profit / 4,
            "plates": sum(r["plates"] for r in rows), "skipped": skipped}


def _html(order: dict, n: dict, number: str) -> str:
    logo = LOGO.read_text() if LOGO.exists() else ""
    cust = (order.get("customer") or {}).get("name") or order.get("notes") or ""
    from batsy.shop import partners

    e = html.escape
    q = n["qty"]
    sp = partners.get()
    COST_SIDES, PROFIT_SIDES = tuple(sp["cost"]), tuple(sp["profit"])
    n = {**n, "cost_each": n["total_cost"] / len(COST_SIDES), "profit_each": n["profit"] / len(PROFIT_SIDES)}
    part_rows = "".join(
        f"<tr><td><b>{e(r['name'])}</b><br><span class=m>{e(r['file'])}</span></td>"
        f"<td>{''.join(f'<span class=chip style=\"background:{c}\"></span>{e(nm)} ' for nm, c in r['colours'])}<br><span class=m>{r['size'][0]} × {r['size'][1]} × {r['size'][2]} mm</span></td>"
        f"<td class=r>{r['per_plate']}</td><td class=r>{e(str(r['plate_time']))}<br><span class=m>{r['plate_grams']:.1f} g</span></td>"
        f"<td class=r>{r['min_each']:.1f} min<br><span class=m>{r['grams_each']:.2f} g</span></td><td class=r>{r['changes']}</td>"
        f"<td class=r>{r['plates']}</td><td class=r>{_rs(n['per_part_cost'].get(r['name'], 0))}</td>"
        f"<td class=r><b>{_rs(n['per_part_cost'].get(r['name'], 0) * q)}</b></td></tr>" for r in n["rows"])
    cost_rows = "".join(f"<tr><td>{s}</td><td>Making cost share</td><td class=r>{_rs(n['cost_each'])}</td></tr>" for s in COST_SIDES)
    profit_rows = "".join(f"<tr><td>{s}</td><td>Profit share</td><td class=r>{_rs(n['profit_each'])}</td></tr>" for s in PROFIT_SIDES)
    pay = {s: 0.0 for s in dict.fromkeys(COST_SIDES + PROFIT_SIDES)}
    for s in COST_SIDES:
        pay[s] += n["cost_each"]
    for s in PROFIT_SIDES:
        pay[s] += n["profit_each"]
    settle = "".join(f"<tr><td>{s}</td><td class=r>{_rs(n['cost_each']) if s in COST_SIDES else '–'}</td>"
                     f"<td class=r>{_rs(n['profit_each']) if s in PROFIT_SIDES else '–'}</td><td class=r><b>{_rs(pay[s])}</b></td></tr>" for s in pay)
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
@page {{ size: A4; margin: 14mm 13mm; }}
* {{ box-sizing: border-box; }}
body {{ font: 10.5px/1.45 'Helvetica Neue', Arial, sans-serif; color: #171717; margin: 0; }}
header {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #171717; padding-bottom: 10px; }}
header svg {{ height: 62px; width: auto; }}
.ttl {{ text-align: right; }} .ttl h1 {{ font-size: 20px; margin: 0; letter-spacing: .5px; }} .ttl div {{ color: #555; }}
.tag {{ display: inline-block; border: 1.5px solid #171717; padding: 1px 8px; font-weight: 700; font-size: 9.5px; letter-spacing: 1px; margin-top: 4px; }}
h2 {{ font-size: 12px; text-transform: uppercase; letter-spacing: 1px; margin: 16px 0 6px; border-bottom: 1px solid #bbb; padding-bottom: 3px; }}
.meta {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 10px; }}
.meta div {{ border: 1px solid #ccc; padding: 6px 8px; border-radius: 4px; }} .meta b {{ display: block; font-size: 9px; text-transform: uppercase; color: #666; letter-spacing: .6px; }}
table {{ width: 100%; border-collapse: collapse; }} th, td {{ padding: 5px 6px; border-bottom: 1px solid #ddd; text-align: left; vertical-align: top; }}
th {{ background: #f2f2f2; font-size: 9px; text-transform: uppercase; letter-spacing: .5px; }} .r {{ text-align: right; font-variant-numeric: tabular-nums; }}
.m {{ color: #777; font-size: 9px; }} .chip {{ display: inline-block; width: 9px; height: 9px; border-radius: 2px; border: 1px solid #0003; margin-right: 3px; vertical-align: -1px; }}
.tot td {{ border-top: 2px solid #171717; font-weight: 700; }}
.two {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
.big {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 6px; }}
.big div {{ border: 1.5px solid #171717; border-radius: 6px; padding: 8px 10px; text-align: center; }} .big b {{ display: block; font-size: 17px; }} .big span {{ font-size: 9px; text-transform: uppercase; color: #555; letter-spacing: .6px; }}
.note {{ font-size: 9.5px; color: #444; margin-top: 8px; }} footer {{ margin-top: 18px; border-top: 1px solid #bbb; padding-top: 6px; color: #777; font-size: 9px; display: flex; justify-content: space-between; }}
</style></head><body>
<header><div>{logo}</div><div class=ttl><h1>INTERNAL INVOICE</h1><div>Cost and profit split</div><span class=tag>NOT FOR THE CUSTOMER</span></div></header>
<div class=meta><div><b>Invoice no.</b>{e(number)}</div><div><b>Date</b>{time.strftime('%d-%m-%Y')}</div><div><b>Order</b>{e(order.get('code',''))}</div><div><b>Customer</b>{e(cust)}</div>
<div><b>Job</b>{e(order.get('title',''))}</div><div><b>Quantity</b>{q} sets</div><div><b>Status</b>{e(str(order.get('status','')))}</div><div><b>Printed on</b>Bambu Lab P1S + AMS</div></div>

<h2>1. The job, part by part</h2>
<table><tr><th>Part</th><th>Colours · size</th><th class=r>Per plate</th><th class=r>One plate</th><th class=r>Each piece</th><th class=r>Colour changes</th><th class=r>Plates for {q}</th><th class=r>Cost each</th><th class=r>Cost × {q}</th></tr>
{part_rows}
<tr class=tot><td colspan=6>Total for {q} sets</td><td class=r>{n['plates']}</td><td class=r>{_rs(n['set_cost'])} a set</td><td class=r>{_rs(n['total_cost'])}</td></tr></table>
<div class=note>Sliced in OrcaSlicer for the Bambu Lab P1S (0.4 mm nozzle, 0.20 mm layers, Bambu PLA Basic, one filament per colour, prime tower and colour-change waste included). Pieces are packed as many to a plate as fit.
One set = {n['set_grams']:.2f} g and {n['set_min']} min of print time. All {q}: {n['kg']:.2f} kg of filament and {n['hours']:.1f} h on the printer.</div>

<h2>2. Making cost</h2>
<table><tr><th>Item</th><th class=r>One set</th><th class=r>All {q}</th></tr>
<tr><td>Filament</td><td class=r>{_rs(n['set_filament'])}</td><td class=r>{_rs(n['set_filament'] * q)}</td></tr>
<tr><td>Machine time, power and upkeep</td><td class=r>{_rs(n['set_cost'] - n['set_filament'])}</td><td class=r>{_rs(n['total_cost'] - n['set_filament'] * q)}</td></tr>
<tr class=tot><td>Making cost</td><td class=r>{_rs(n['set_cost'])}</td><td class=r>{_rs(n['total_cost'])}</td></tr></table>
<div class=note>From Batsy's cost formula (filament price, printer wear, power). It is the cost to print, not a selling price. Labour is not included.</div>

<h2>3. Sale and profit</h2>
<div class=big><div><span>Agreed price</span><b>{_rs(n['price'])}</b><span>{_rs(n['price'] / q)} a set</span></div><div><span>Making cost</span><b>{_rs(n['total_cost'])}</b><span>{_rs(n['total_cost'] / q)} a set</span></div>
<div><span>Profit</span><b>{_rs(n['profit'])}</b><span>{_rs(n['profit'] / q)} a set</span></div><div><span>Margin</span><b>{n['margin']:.1f}%</b><span>of the price</span></div></div>
<div class=note>{('Left out: the order also lists ' + e(', '.join(n['skipped'])) + ' (no 3MF received for it).<br>') if n['skipped'] else ''}Paid so far: {_rs(float(order.get('paid') or 0))}. Price as agreed in the order ({e(order.get('code',''))}); this invoice does not change it.</div>

<h2>4. The split</h2>
<div class=two><div><table><tr><th>Making cost ÷ {len(COST_SIDES)}</th><th></th><th class=r>Amount</th></tr>{cost_rows}<tr class=tot><td colspan=2>Total</td><td class=r>{_rs(n['total_cost'])}</td></tr></table></div>
<div><table><tr><th>Profit ÷ {len(PROFIT_SIDES)}</th><th></th><th class=r>Amount</th></tr>{profit_rows}<tr class=tot><td colspan=2>Total</td><td class=r>{_rs(n['profit'])}</td></tr></table></div></div>

<h2>5. Settlement per person</h2>
<table><tr><th>Party</th><th class=r>Share of making cost</th><th class=r>Share of profit</th><th class=r>Total</th></tr>{settle}
<tr class=tot><td>All</td><td class=r>{_rs(n['total_cost'])}</td><td class=r>{_rs(n['profit'])}</td><td class=r>{_rs(n['price'])}</td></tr></table>
<div class=note>Split as set in PrintDesk Pro (Partners): the making cost in {len(COST_SIDES)} equal shares ({', '.join(COST_SIDES)}), the profit in {len(PROFIT_SIDES)} equal shares ({', '.join(PROFIT_SIDES)}). The shares add up to the agreed price.</div>

<footer><span>DreamForge · internal use only</span><span>{e(number)} · made by Batsy from the order and the P1S slices</span></footer>
</body></html>"""


def build(code: str) -> Path:
    order = _find_order(code)
    n = numbers(order)
    OUT.mkdir(parents=True, exist_ok=True)
    seq = len(list(OUT.glob(f"INT-{order['code']}-*.pdf"))) + 1
    number = f"INT-{order['code']}-{seq}"
    doc = _html(order, n, number)
    pdf = OUT / f"{number}.pdf"
    (OUT / f"{number}.json").write_text(json.dumps({k: v for k, v in n.items() if k != "rows"}, default=str, indent=1))
    import os

    from batsy import webread

    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", webread.BROWSERS)  # (the browser Batsy already has)
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.set_content(doc, wait_until="load")
        pg.pdf(path=str(pdf), format="A4", print_background=True, margin={"top": "14mm", "bottom": "14mm", "left": "13mm", "right": "13mm"})
        b.close()
    log.info("internal invoice %s: cost %.0f, profit %.0f", number, n["total_cost"], n["profit"])
    return pdf
