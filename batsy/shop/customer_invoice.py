"""The customer's invoice: what they ordered, the price for one, the total, what they paid and what is left. Nothing about
costs or profit (that is the internal invoice, internal_invoice.py). A PDF with the DreamForge logo.

  build(order_ref)  -> Path to the PDF (shop/files/invoices/INV-<order>-<n>.pdf), from the order in the books. The price is the order's
                       agreed price (price_override, else the charge); this never changes it.
"""
import html
import logging
import re
import time
from pathlib import Path

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.invoice")
LOGO = DATA_DIR / "shop" / "assets" / "dreamforge_logo.svg"
OUT = DATA_DIR / "shop" / "files" / "invoices"


def _rs(x: float) -> str:
    return f"₹{x:,.0f}" if abs(x - round(x)) < 0.005 else f"₹{x:,.2f}"


def _find(ref: str) -> dict:
    from batsy.shop import jobs

    ref = (ref or "").lower().strip()
    hits = [o for o in jobs.orders("", 300) if ref in (o.get("code", "").lower(), str(o.get("id"))) or
            (ref and (ref in (o.get("notes") or "").lower() or ref in ((o.get("customer") or {}).get("name") or "").lower()
                      or ref in (o.get("title") or "").lower()))]
    hits = [o for o in hits if o.get("status") not in ("cancelled",)] or hits
    if not hits:
        raise ValueError(f"I can't find an order for '{ref}'.")
    return sorted(hits, key=lambda o: o.get("updated") or 0, reverse=True)[0]


def _details(parts: list[dict]) -> list[dict]:
    """What the customer can know about each item: size, colours, material. From the 3MF we were sent when there is one, else the
    part's own options."""
    out = []
    try:
        from batsy import colorjob

        files = {f.name.replace(" (1)", "").lower().replace("_", " "): f for f in colorjob.recent(24 * 90 * 60)}
    except Exception:
        colorjob, files = None, {}
    for p in parts:
        name = p.get("name") or ""
        d = {"name": name, "size": "", "height": "", "weight": "", "colours": "", "material": ""}
        est = p.get("estimate") or {}
        if est.get("size_mm"):  # (what Batsy measured when the file came in: X × Y × Z, Z is the height)
            x, y, z = est["size_mm"]
            d["size"], d["height"] = f"{x:g} × {y:g} × {z:g} mm", f"{z:g} mm"
        if est.get("grams_each"):
            d["weight"] = f"{est['grams_each']:.0f} g"
        f = next((v for k, v in files.items() if name and name.lower() in k), None)
        if f is not None and colorjob is not None:
            try:
                a = colorjob.analyze(f)
                d["size"] = f"{a['size_mm'][0]:g} × {a['size_mm'][1]:g} × {a['size_mm'][2]:g} mm"
                d["height"] = f"{a['size_mm'][2]:g} mm"
                solid = sum(c["solid_grams"] for c in a["parts"])  # the finished piece (all its colours), not the purge
                d["weight"] = f"{solid:.1f} g" if solid < 10 else f"{solid:.0f} g"
                d["colours"] = ", ".join(dict.fromkeys(c["name"] for c in a["parts"] if c["name"]))
            except Exception:
                pass
        opt = p.get("options") or {}
        mat = str(opt.get("material") or "").strip()
        d["material"] = mat if mat and not mat.lower().startswith("generic") else "PLA"
        if not d["colours"] and opt.get("colour"):
            d["colours"] = str(opt.get("colour"))
        out.append(d)
    return out


def _html(o: dict, number: str) -> str:
    e = html.escape
    cust = o.get("customer") or {}
    parts = [p for p in (o.get("parts") or []) if (p.get("name") or "").strip().lower() != "part"] or (o.get("parts") or [])  # (a stray placeholder part is not on the bill)
    qty = max([p.get("qty") or 1 for p in parts] or [1])
    m = re.match(r"\s*(\d+)\s+(?:sets?|pcs|pieces|units)\b", o.get("title") or "", re.I)  # "40 sets: ..." the order's own count
    if m:
        qty = int(m.group(1))
    total = float(o.get("price_override") or o.get("charge") or o.get("price") or 0)
    discount = float(o.get("discount") or 0)
    paid = float(o.get("paid") or 0)
    unit = total / qty if qty else total
    same_qty = bool(m) or len({p.get("qty") or 1 for p in parts}) <= 1
    desc = e(o.get("title") or "Custom 3D printing")
    sub = ", ".join(e(p.get("name") or "") for p in parts if (p.get("name") or "").lower() != "part") if parts else ""
    logo = LOGO.read_text() if LOGO.exists() else ""
    if same_qty:
        line = (f"<tr><td><b>{desc}</b>" + (f"<br><span class=m>Each set: {sub.replace(', ', ' + ')}</span>" if sub and sub not in desc and not m else "") +
                f"</td><td class=r>{qty}</td><td class=r>{_rs(unit)}</td><td class=r><b>{_rs(total)}</b></td></tr>")
    else:  # different quantities: the parts listed, the agreed total on one line
        items = "".join(f"<br><span class=m>{e(p.get('name') or '')} × {p.get('qty') or 1}</span>" for p in parts)
        line = f"<tr><td><b>{desc}</b>{items}</td><td class=r>1</td><td class=r>{_rs(total)}</td><td class=r><b>{_rs(total)}</b></td></tr>"
    due = total - discount - paid
    det = _details(parts)
    qty_per = {p.get("name"): 1 for p in parts}
    details_html = ""
    if det:
        rows = "".join(f"<tr><td><b>{e(d['name'])}</b></td><td>{e(d['size']) or '–'}</td><td>{e(d['height']) or '–'}</td><td>{e(d['weight']) or '–'}</td><td>{e(d['colours']) or '–'}</td><td>{e(d['material'])}</td></tr>" for d in det)
        details_html = ("<div class=sec>About your items" + (f" <span class=m>(each set has one of each)</span>" if m and len(det) > 1 else "") +
                        f"</div><table class=det><tr><th>Item</th><th>Size (W × D × H)</th><th>Height</th><th>Weight</th><th>Colours</th><th>Material</th></tr>{rows}</table><div class=m style='margin-top:4px'>Sizes are the finished piece. Weight is approximate, for one piece.</div>")
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
@page {{ size: A4; margin: 16mm 15mm; }}
* {{ box-sizing: border-box; }} body {{ font: 12px/1.5 'Helvetica Neue', Arial, sans-serif; color: #171717; margin: 0; }}
header {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #171717; padding-bottom: 12px; }}
header svg {{ height: 74px; width: auto; }} .ttl {{ text-align: right; }} .ttl h1 {{ font-size: 26px; margin: 0; letter-spacing: 1px; }}
.two {{ display: grid; grid-template-columns: 1fr 1fr; gap: 24px; margin-top: 18px; }}
.two b {{ display: block; font-size: 10px; text-transform: uppercase; letter-spacing: .8px; color: #666; margin-bottom: 3px; }}
table {{ width: 100%; border-collapse: collapse; margin-top: 22px; }} th, td {{ padding: 9px 8px; border-bottom: 1px solid #ddd; text-align: left; vertical-align: top; }}
th {{ background: #f2f2f2; font-size: 10px; text-transform: uppercase; letter-spacing: .6px; }} .r {{ text-align: right; font-variant-numeric: tabular-nums; }}
.m {{ color: #777; font-size: 10.5px; }} .sec {{ margin-top: 22px; font-size: 10px; text-transform: uppercase; letter-spacing: .8px; color: #666; font-weight: 700; }} .det {{ margin-top: 6px; }} .det td, .det th {{ padding: 6px 8px; }}
.sum {{ width: 46%; margin-left: auto; margin-top: 14px; }} .sum td {{ border: 0; padding: 5px 8px; }} .sum .big td {{ border-top: 2px solid #171717; font-size: 15px; font-weight: 700; padding-top: 9px; }}
.thanks {{ margin-top: 40px; text-align: center; font-size: 13px; }} footer {{ position: fixed; bottom: 0; left: 0; right: 0; border-top: 1px solid #bbb; padding-top: 6px; color: #777; font-size: 10px; text-align: center; }}
</style></head><body>
<header><div>{logo}</div><div class=ttl><h1>INVOICE</h1><div>{e(number)}</div><div class=m>Date: {time.strftime('%d-%m-%Y')}</div></div></header>
<div class=two><div><b>Billed to</b>{e(cust.get('name') or o.get('notes') or '')}{('<br>' + e(cust.get('phone'))) if cust.get('phone') else ''}{('<br>' + e(cust.get('email'))) if cust.get('email') else ''}</div>
<div style="text-align:right"><b>Order</b>{e(o.get('code', ''))}</div></div>
{details_html}
<table><tr><th>Description</th><th class=r>Qty</th><th class=r>Price for 1</th><th class=r>Amount</th></tr>{line}</table>
<table class=sum><tr><td>Total</td><td class=r>{_rs(total)}</td></tr>
{f'<tr><td>Discount</td><td class=r>− {_rs(discount)}</td></tr>' if discount else ''}
{f'<tr><td>Paid</td><td class=r>− {_rs(paid)}</td></tr>' if paid else ''}
<tr class=big><td>{'Balance due' if paid or discount else 'Amount due'}</td><td class=r>{_rs(due)}</td></tr></table>
<div class=thanks>Thank you for your order.</div>
<footer>DreamForge · 3D printing</footer></body></html>"""


def build(ref: str) -> Path:
    o = _find(ref)
    OUT.mkdir(parents=True, exist_ok=True)
    number = f"INV-{o['code']}-{len(list(OUT.glob(f'INV-{o['code']}-*.pdf'))) + 1}"
    doc = _html(o, number)
    pdf = OUT / f"{number}.pdf"
    import os

    from batsy import webread

    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", webread.BROWSERS)
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.set_content(doc, wait_until="load")
        pg.pdf(path=str(pdf), format="A4", print_background=True, margin={"top": "16mm", "bottom": "16mm", "left": "15mm", "right": "15mm"})
        b.close()
    log.info("customer invoice %s", number)
    return pdf
