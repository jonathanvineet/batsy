"""The company's ERP surface as voice/text tools. Seven tools with an `action` each: the model's list stays short.
Every tool returns the receipt's honest state in words (drafted / needs your OK / queued / accepted / failed) via erp.spoken,
and 'completed' only when the system of record confirmed it."""
import json
import re
import threading

from batsy.cortex_tools import _s, tool
from batsy.shop import erp, ops

WORDS = (r"order|orders|envoys?|quote|quotes|slice|reslice|print|printing|queue|printer|job|deliver|paid|payment|owe|owed|invoice|customer|"
         r"profit|revenue|dashboard|supply|shortage|supplier|purchase|material|spool|website|product|listing|instagram|reel|"
         r"post|caption|hashtag|calendar|story|carousel|confirm|approve|reprint|filament|stl|expense|rates?|erp|dreamforge|printdesk")


class _As(threading.local):
    actor: dict | None = None
    group: str = ""  # 'finest' when the WhatsApp turn is in World's Finest: follow-ups post back there
    files: list | None = None  # files this turn wants posted with the reply (the WhatsApp group)


acting = _As()  # set for one turn by a path that knows who's asking (shop/whatsapp.py: the sender, as staff or admin)


def _actor(app) -> dict:
    # the workstation's voice and text are the admin; the web path passes its own; WhatsApp sets `acting` for its turn
    return acting.actor or erp.person("Jonathan", "admin")


def _run(app, group: str, action: str, args: dict, **named):
    extra = {}
    if args.get("extra"):
        try:
            extra = json.loads(args["extra"]) if isinstance(args["extra"], str) else dict(args["extra"])
        except ValueError:
            return "The extra details weren't valid JSON.", False
    merged = {**{k: v for k, v in args.items() if k != "extra" and v not in (None, "")}, **extra, **named}
    if merged.pop("confirm", False) or action == "confirm":
        return erp.spoken(ops.confirm_last(app, _actor(app), bed_clear=bool(merged.get("bed_clear"))))
    return erp.spoken(ops.dispatch(app, _actor(app), group, action, merged))


COMMON = {"action": _s("what to do"), "ref": _s("which order/product/post: a name, code, 'Rehaan's order', or 'it'"),
          "text": _s("title, caption or note"), "amount": {"type": "number"}, "number": {"type": "integer"}, "qty": {"type": "integer"},
          "when": _s("a time like 'friday 6pm'"), "confirm": {"type": "boolean"}, "extra": _s("JSON of any other fields")}


@tool("erp_orders", "DreamForge orders. action: find|create|edit|group|link|status|deliver|cancel|delete|balance|pay|collect|confirm_order|send_invoice|profit|confirm. profit = what an order cost to make, the profit and the split (admin only; ref = order code or customer name; use it for 'what's the profit on Megha's order' or 'cost and profit'). send_invoice = send the customer's invoice PDF to the customer on WhatsApp (sends at once when asked: \"send Megha's invoice\"; never ask for a yes). To CONFIRM AN ORDER IN ONE STEP (quote -> confirmed: queues it, tells the customer, posts the invoice in the group and asks whether to send it to the customer; the answer \"yes\" sends it) use action confirm_order with ref = the order code or customer name and amount = the price if they said one (\"confirm Megha for 100\" = confirm_order, amount 100: it also attaches the model file they sent lately; never do those separately and never ask for a yes on the price). To SET THE PRICE of an order use action edit with amount = the price (it asks for a yes first). 'Confirm Megha for 100rps' = edit (amount 100), then, after the yes, confirm_order. action confirm alone only says yes to a question Batsy just asked ('Needs your OK'); never use it to confirm an order. group = merge several orders into one for one customer (ref = the order codes or names, comma-separated; text = customer name; extra = title; amount = one agreed price for the lot). pay RECORDS a payment received; collect needs a payment provider. Dangerous steps ask for confirm first.",
      COMMON, ("action",), tags=WORDS, acts=True, needs=WORDS)
def t_orders(app, action: str, ref: str = "", text: str = "", amount: float = 0, when: str = "", confirm: bool = False, extra: str = "", **kw):
    if action in ("confirmorder", "approve", "accept"):
        action = "confirm_order"
    m = {"find": {}, "create": {"customer": ref, "title": text, "due": when},
         "edit": {**({"notes": text} if text else {}), **({"price_override": amount} if amount else {})},
         "pay": {"amount": amount}, "status": {"status": text}, "confirm_order": {"amount": amount}}.get(action, {})
    if action == "group":
        m = {"refs": [r.strip() for r in ref.split(",") if r.strip()], "customer": text, "title": extra, "price": amount or None}
        return _run(app, "orders", action, {"confirm": confirm}, **m)
    return _run(app, "orders", action, {"ref": ref, "confirm": confirm, "extra": extra}, **m)


@tool("erp_quote", "Quote a job. For a price from grams and hours with no order (a slicer screenshot, \"how much for 5 g, 20 min?\") use action quick with extra {\"grams\": 5.72, \"hours\": 0.3, \"qty\": 1} (hours = minutes / 60). manual ADDS a part to an existing order (needs ref): never use it for a plain price. A SPLIT-UP, breakdown or budget of a set made of several parts (what each part weighs and takes, what a set costs to print, filament and hours for the whole run, profit) = action split with extra {\"parts\": [{\"name\": \"Front medallion\", \"grams\": 5.72, \"hours\": 0.295}, ...], \"qty\": 40, \"price_each\": 60}: take the grams and minutes from the pictures and quotes earlier in this chat, never invent them; if you don't have them, ask. action: quick | split | manual | model (a file path) | options (part number + extra settings) | status | reprice. Labels what's an estimate, slicer figure or agreed price.",
      COMMON, ("action",), tags=WORDS, acts=True, needs=WORDS)
def t_quote(app, action: str, ref: str = "", text: str = "", amount: float = 0, number: int = 0, qty: int = 1, confirm: bool = False, extra: str = "", **kw):
    m = {"manual": {"name": text, "qty": qty}, "model": {"path": text, "qty": qty}, "options": {"part": number, "qty": qty}, "status": {"part": number}}.get(action, {})
    if action == "quick":
        m = {"qty": qty}
    elif action == "split":
        m = {"qty": qty} if qty > 1 else {}
    return _run(app, "quote", action, {"ref": ref, "confirm": confirm, "extra": extra}, **m)


@tool("erp_color", "COLOUR 3MF files (several filaments: gold, black, red...) that the team sent in WhatsApp, for a job the company's colour printer (Bambu P1S with AMS) will print: Jonathan has no colour printer, so this slices them for that machine and gives real time and plastic. action files = the model files received lately; view = what a file is (colours, size, plastic per colour) and its 3D viewer link (value = part of the file name); invoice = the INTERNAL invoice PDF (DreamForge logo: making cost split in 2 between DreamForge and Eucreate3D, profit split in 4: Jonathan, Rehaan, Karan, Eucreate3D) for the order the files belong to (value = order code or customer, e.g. PD-2612-003 or Karuna) and posts it in the chat; quote = slice every file received lately (or those matching value) for the P1S and price the set (number = how many sets, e.g. 40; each file is one part of a set). For 'quote the Karuna print' call quote directly, with number = the quantity. Say the printer is the P1S and that the figures include colour-change waste.",
      {"action": {"type": "string", "enum": ["files", "view", "quote", "invoice"]}, "value": {"type": "string", "description": "part of a file name, or empty for all lately received"},
       "number": {"type": "integer", "description": "how many sets to quote (default 1)"}}, ("action",),
      tags=r"3mf|colou?r|multi.?colou?r|p1s|bambu|ams|karuna|medallion|snooker|files? (?:i|we) sent|viewer", acts=False, needs=r"(?i)3mf|colou?r|p1s|bambu|file|medallion|snooker|karuna|quote|view")
def t_color(app, action: str, value: str = "", number: int = 1, **kw):
    import json as _json
    from urllib.parse import quote as _q

    from batsy import colorjob

    if action == "invoice":
        from batsy.shop import internal_invoice, sendfile

        try:
            pdf = internal_invoice.build(value or "Karuna")
        except Exception as e:
            return f"I couldn't make the internal invoice: {str(e)[:200]}", False
        if acting.files is not None:
            acting.files.append(sendfile.payload({"name": pdf.name, "mime": "application/pdf", "data": pdf.read_bytes()}))
        return (f"Made the internal invoice {pdf.stem} (DreamForge logo, job by part, making cost, profit, the split: cost ÷ 2 between DreamForge and "
                f"Eucreate3D, profit ÷ 4 between Jonathan, Rehaan, Karan and Eucreate3D). It is attached in the chat." if acting.files is not None
                else f"Made the internal invoice: {pdf}"), True
    files = colorjob.recent(24 * 7 * 60)
    if value:
        words = [w for w in value.lower().replace("_", " ").split() if len(w) > 2 and w not in {"the", "file", "files", "print", "set", "sets", "3mf"}]
        hit = [f for f in files if all(w in f.name.lower().replace("_", " ") for w in words)] if words else []
        files = hit or files
    files = [f for f in files if f.suffix.lower() == ".3mf"] or files
    # the same name sent twice: the newest copy only
    seen, uniq = set(), []
    for f in files:
        k = f.name.replace(" (1)", "").lower()
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    files = uniq
    if not files:
        return "I haven't received any 3MF files in WhatsApp lately. Send them in the group again.", False
    if action == "files":
        return "Received lately: " + "; ".join(f"{f.name}" for f in files), True
    rows, parts = [], []
    for f in files[:6]:
        try:
            a = colorjob.analyze(f)
        except Exception as e:
            rows.append(f"{f.name}: couldn't read it ({str(e)[:80]})")
            continue
        names = ", ".join(f"{p['name']} {p['color']}" for p in a["parts"])
        link = f"/app/color.html?file={_q(f.name)}"
        if action == "view":
            rows.append(f"{a['title']}: {a['colors']} colours ({names}), {a['size_mm'][0]} x {a['size_mm'][1]} x {a['size_mm'][2]} mm, "
                        f"about {sum(p['solid_grams'] for p in a['parts']):.1f} g solid. 3D viewer: {link}")
            continue
        try:
            fits = colorjob.fit_copies(colorjob.parse(f)["parts"])[0]
            per = max(1, min(fits, 12, number if number > 1 else 12))  # as many to a plate as fit: that is how they would really be printed
            r = colorjob.slice(f, quantity=max(1, number), per_plate=per, label=f"x{per}")
        except Exception as e:
            rows.append(f"{a['title']}: couldn't slice it for the P1S ({str(e)[:100]})")
            continue
        hrs, gms = r.get("hours", 0) / per, r.get("grams", 0) / per
        parts.append({"name": a["title"].replace("QPOWER ", ""), "grams": round(gms, 2), "hours": round(hrs, 3)})
        rows.append(f"{a['title']} ({a['colors']} colours): {per} per plate = {r.get('time')} and {r.get('grams')} g a plate, "
                    f"{hrs * 60:.0f} min and {gms:.1f} g each piece, {r.get('changes')} colour changes. Viewer: {link}")
    head = "Sliced on the Bambu Lab P1S (AMS), 0.20 mm, Bambu PLA; colour-change waste is in the numbers."
    deal = None
    if action == "quote" and parts and number <= 1:  # no quantity said: the order already in the books for these parts has it, and the agreed price
        try:
            from batsy.shop import jobs as _jobs

            names = {p["name"].lower() for p in parts}
            for o_ in _jobs.orders("", 100):
                if o_.get("status") in ("delivered", "cancelled"):
                    continue
                have = {(x.get("name") or "").lower().replace("qpower ", "") for x in o_.get("parts") or []}
                if names and names <= have:
                    q_ = max((x.get("qty") or 1) for x in o_["parts"])
                    deal = {"code": o_["code"], "customer": (o_.get("customer") or {}).get("name") or o_.get("notes") or "", "qty": int(q_),
                            "price": float(o_.get("price_override") or o_.get("charge") or o_.get("price") or 0)}
                    number = deal["qty"]
                    break
        except Exception:
            log.exception("erp_color: order lookup") if "log" in globals() else None
    if action == "quote" and parts:
        q = t_quote(app, "split", extra=_json.dumps({"parts": parts, "qty": max(1, number)}), qty=max(1, number))
        money = ""
        try:
            import re as _re

            m_ = _re.findall(r"₹([\d,]+(?:\.\d+)?) to print", q[0] if isinstance(q, tuple) else str(q))
            cost = float(m_[-1].replace(",", "")) if m_ else 0.0
            if deal and cost:
                profit = deal["price"] - cost
                money = (f"\nThe order is already in the books: {deal['code']} {deal['customer']}, {deal['qty']} sets, agreed price Rs {deal['price']:,.0f} "
                         f"(Rs {deal['price'] / deal['qty']:,.0f} a set). Making cost Rs {cost:,.0f}, profit Rs {profit:,.0f} (Rs {profit / deal['qty']:,.0f} a set). "
                         f"As they split it: making cost / 2 = Rs {cost / 2:,.0f} each; profit / 4 = Rs {profit / 4:,.0f} each. Say this, do not ask for the quantity or price again.")
        except Exception:
            pass
        out = (head + money + "\nTELL THEM THIS, as written (the cost to print, not a selling price):\n" + (q[0] if isinstance(q, tuple) else str(q)) +
               "\n\nPer file (the viewer link is for them to open):\n" + "\n".join(rows) +
               "\n\nDo not work out any figure of your own and do not mix the per-plate numbers into the per-set ones. If they want a selling "
               "price, ask what they want per set.")
        return out, True
    out = head + "\n" + "\n".join(rows)
    return out, True


@tool("erp_invoice", "Make an INVOICE PDF (with the DreamForge logo) for an order and post it in the chat. kind customer (the default: 'invoice', 'bill', 'make the invoice for Karuna') = what the CUSTOMER gets: the item, quantity, price for 1, the total, paid and balance; it never shows costs or profit. kind internal = the team's INTERNAL invoice (making cost, profit and who gets what: only for the team, never send it to a customer). ref = the order code or the customer's name (PD-2612-003, Karuna).",
      {"ref": {"type": "string", "description": "order code or customer name"}, "kind": {"type": "string", "enum": ["customer", "internal"]}}, ("ref",),
      tags=r"invoice|bill\b|receipt", acts=False, needs=r"(?i)invoice|bill|receipt")
def t_invoice(app, ref: str, kind: str = "customer", **kw):
    from batsy.shop import sendfile

    try:
        if kind == "internal":
            from batsy.shop import internal_invoice

            pdf = internal_invoice.build(ref)
        else:
            from batsy.shop import customer_invoice

            pdf = customer_invoice.build(ref)
    except Exception as e:
        return f"I couldn't make the invoice: {str(e)[:200]}", False
    if acting.files is None:
        return f"Made {pdf.stem} ({pdf}).", True
    acting.files.append(sendfile.payload({"name": pdf.name, "mime": "application/pdf", "data": pdf.read_bytes()}))
    return (f"Made {pdf.stem}: the customer invoice with the price for 1 and the total, no costs or profit. It is attached." if kind != "internal"
            else f"Made the internal invoice {pdf.stem} (team only). It is attached."), True


@tool("erp_production", "Production and the printer. action: status|move|batch|start|control (extra {\"action\":\"pause|resume|stop\"})|cancel|reprint|outcome|log_failure|confirm. start asks first and needs the bed clear; say confirm with bed_clear true.",
      COMMON, ("action",), tags=WORDS, acts=True, needs=WORDS)
def t_production(app, action: str, ref: str = "", text: str = "", number: int = 0, confirm: bool = False, extra: str = "", **kw):
    m = {"start": {"job": number}, "move": {"job": number, "where": text}, "batch": {"job": number, "per_plate": kw.get("qty", 1)},
         "cancel": {"job": number}, "reprint": {"job": number}, "outcome": {"run": number, "reason": text}}.get(action, {})
    if action == "control":
        m["reason"] = text
    return _run(app, "production", action, {"ref": ref, "confirm": confirm, "extra": extra}, **m)


@tool("erp_reports", "Money and the machine. action: dashboard (the site's numbers) | pnl (Batsy's) | misc (extra {\"what\":\"owed|expenses|utilization|losses|spools|rates|customer|staff|audit\"}) | reconcile. Names which source and range.",
      COMMON, ("action",), tags=WORDS, acts=False, needs=WORDS)
def t_reports(app, action: str, ref: str = "", number: int = 0, extra: str = "", **kw):
    m = {"days": number} if number else {}
    return _run(app, "reports", action, {"ref": ref, "extra": extra}, **m)


@tool("erp_supply", "SupplyGuard procurement. action: status | read (extra {\"what\":\"context|at_risk|shortages|suppliers|recovery\"}) | event (extra {\"type\":\"purchase_order.created\",\"data\":{...}}).",
      COMMON, ("action",), tags=WORDS, acts=True, needs=WORDS)
def t_supply(app, action: str, extra: str = "", confirm: bool = False, **kw):
    return _run(app, "supply", action, {"extra": extra, "confirm": confirm})


@tool("erp_site", "The DreamForge website products. action: list|preview|publish (create/update/delete with extra {\"action\":\"create\",\"title\":...,\"image\":path}) . Always previews first; going live needs confirm.",
      COMMON, ("action",), tags=WORDS, acts=True, needs=WORDS)
def t_site(app, action: str, ref: str = "", text: str = "", confirm: bool = False, extra: str = "", **kw):
    m = {"query": text} if action == "list" else {"ref": ref}
    return _run(app, "cms", action, {"confirm": confirm, "extra": extra}, **m)


@tool("erp_social", "Instagram and the social calendar. action: models|draft|revise|preview|approve|cancel|calendar|connection|capability|confirm. Nothing posts publicly without approve + confirm; edits cancel an approval.",
      COMMON, ("action",), tags=WORDS, acts=True, needs=WORDS)
def t_social(app, action: str, ref: str = "", text: str = "", when: str = "", confirm: bool = False, extra: str = "", **kw):
    m = {"draft": {"caption": text, "when": when}, "revise": {"id": ref, "when": when, **({"caption": text} if text else {})},
         "models": {"topic": text}, "capability": {"what": text}}.get(action, {"id": ref} if ref else {})
    return _run(app, "social", action, {"confirm": confirm, "extra": extra}, **m)


@tool("erp_followup", "Follow-ups in the company group. action add: ref = who (a team member's name), text = what they must do, at = the clock time when the user names one (for 'at 8pm' pass at='8pm': it is worked out exactly), else number = minutes from now until Batsy texts them in the group asking for an update (60 if no time was given; for a deadline ask a bit before it). She texts the group tagging them; if they write nothing for an hour after that, she phones them for an update. action list = what is being followed. action cancel (ref = the person, or empty for all) / done (the same: the work is finished).",
      {"action": _s("add | list | cancel | done"), "ref": _s("the team member's name"), "text": _s("what they must do"),
       "number": {"type": "integer"}, "at": _s("a clock time the user gave, e.g. '8pm' or '20:30'")}, ("action",), tags=WORDS + r"|remind|reminder|track|follow|update|deadline|chase", acts=True, needs=WORDS + r"|remind|track|follow")
def t_followup(app, action: str, ref: str = "", text: str = "", number: int = 0, at: str = "", **kw):
    from batsy.shop import followup

    me = _actor(app)
    if action == "list":
        rows = followup.open_items()
        if not rows:
            return "Nothing is being followed.", False
        return "; ".join(f"{r['name']}: {r['what']} ({'asks ' + followup.when_text(r['due']) if r['state'] == 'waiting' else 'asked, waiting for a reply'})"
                         for r in rows), False
    if action in ("cancel", "done"):
        n = followup.finish(ref, "cancelled" if action == "cancel" else "done")
        return (f"Stopped following {n} item(s)." if n else "Nothing to stop."), bool(n)
    who = followup.person(ref) or (followup.person(me["name"]) if not ref else None)
    if not who:
        return f"I don't know who {ref or 'that'} is in the group. Say their name.", False
    mins = followup.minutes_until(at) if at else 0
    r = followup.add(who, text, mins or number or 60, me["name"], grp=getattr(acting, "group", "") or "", explicit=bool(mins or number))
    return (f"Got it. I'll text {who['name']} in the group at {followup.when_text(r['due'])} about: {r['what']}. "
            "If they haven't written back an hour after that, I'll phone them."), True


@tool("erp_hackathons", "The hackathon radar. Every morning Batsy checks about 25 hackathon and competition sites (5-7 AM) and posts the best ones in the World's Finest group at 9 AM. Always give the link of every event you mention (it is in the result), dates as DD-MM-YYYY. action check = run the check now (value = one source name to read only that site, e.g. 'DoraHacks') (takes a few minutes: say so, the answer is posted in the group when it is done); info = one named hackathon: its stored details and what its page says (value = its name): use it to compare an idea with a hackathon's requirements; list = the best ones stored right now, or only those that fit a question (value = 'in person', 'hardware', 'blockchain', 'India', a name: 'IRL' / in person / offline means mode offline or hybrid); queue = put a hackathon on the WATCH LIST (the user says 'put it on que', 'queue it', 'shortlist it', 'keep an eye on it': it looks good and she should watch it: remind in its last 3 days before the deadline and say if its deadline or prize changes); call it DIRECTLY, never call list first (that would replace the list the number refers to) (value = its number from the last list, 'the 1st one', its name, or a link to it: a link works for any event, e.g. a DoraHacks one; she reminds the group in the last 3 days before its deadline); unqueue = take it off; queued = what is on the watch list; post = post the digest to the World's Finest group now; prefs = show the settings; set = change one: key interests (comma list, e.g. 'hardware, blockchain, ai'), min_prize (dollars), top (how many per digest), digest_hour, travel_funded (yes/no), add_source (value 'Name | https://url'), remove_source (the name).",
      {"action": _s("check | list | info | queue | unqueue | queued | post | prefs | set"), "key": _s("for set: interests | min_prize | top | digest_hour | travel_funded | add_source | remove_source"),
       "value": _s("the new value")}, ("action",), tags=r"hackathon|hack|competition|challenge|prize|buildathon|radar", acts=True, needs=r"hackathon|competition|challenge|radar")
def t_hackathons(app, action: str, key: str = "", value: str = "", **kw):
    from batsy.shop import hackathons as hk

    if action == "list":
        q = (value or key or "").strip()
        top = hk.search(q, 8) if q else hk.balanced(8)
        hk.remember(top)
        if not top:
            return (f"Nothing stored matches '{q}'." if q else "Nothing stored yet. Say 'check hackathons now'."), False
        return "\n\n".join(f"{i}. {hk.line(h)}" for i, h in enumerate(top, 1)), False
    if action == "check":
        import threading

        def work():
            try:
                hk.check(app, value or key)
                hk.digest(app, post=True)
                pass
            except Exception:
                import logging
                logging.getLogger("batsy.hackathons").exception("check now")

        threading.Thread(target=work, daemon=True, name="hackathons-now").start()
        return "Checking the hackathon sites now. It takes a few minutes, and I'll post the best ones in World's Finest when it is done.", True
    if action == "queue":
        return hk.queue(value or key), True
    if action == "unqueue":
        return hk.queue(value or key, False), True
    if action == "info":  # one named hackathon: its stored details and what its page says (requirements, tracks, rules)
        h = hk.find(value or key) or hk.find(re.sub(r"\b(the|hack(?:athon)?s?|please|about|for)\b", " ", value or key, flags=re.I).strip())
        if not h:
            return f"I don't have '{value or key}' stored. Send me its link and I'll read it.", False
        out = f"{hk.line(h)}\nLink: {h.get('link')}"
        try:
            from batsy import webread

            page = webread.render(h["link"], limit=6000) if h.get("link") else ""
            if page and re.search(r"not a bot|security check|verify you are human|captcha", page[:600], re.I):
                out += ("\n\n(Its page is behind a bot check, so I can't read the requirements from it, and I won't try to get round that. "
                        "Ask them to paste the requirements or the rules text and I'll compare.)")
            elif page:
                out += "\n\nWhat its page says:\n" + re.sub(r"\s+", " ", page)[:3500]
        except Exception as e:
            out += f"\n(couldn't read its page: {str(e)[:80]})"
        return out, False
    if action == "queued":
        q = hk.queued()
        return ("\n\n".join(f"{i}. {hk.line(h)}" for i, h in enumerate(q, 1)) if q else "The queue is empty."), False
    if action == "post":
        return hk.digest(app, post=True)[:300], True
    p = hk.prefs()
    if action == "prefs":
        return (f"Interests: {', '.join(p['interests'])}. Minimum prize ${p['min_prize_usd']}. Top {p['top']} per digest at {p['digest_hour']} AM "
                f"(check between {p['check_hours'][0]} and {p['check_hours'][-1] + 1} AM). Travel funded preferred: {'yes' if p['prefer_travel_funded'] else 'no'}. "
                f"{len(p['sources'])} sources: {', '.join(p['sources'])}."), False
    k, v = (key or "").lower().strip(), (value or "").strip()
    try:
        if k == "interests":
            p["interests"] = [x.strip() for x in v.split(",") if x.strip()]
        elif k in ("min_prize", "min_prize_usd"):
            p["min_prize_usd"] = float(re.sub(r"[^\d.]", "", v))
        elif k == "top":
            p["top"] = max(1, min(15, int(v)))
        elif k == "digest_hour":
            p["digest_hour"] = max(0, min(23, int(v)))
        elif k == "travel_funded":
            p["prefer_travel_funded"] = v.lower() in ("yes", "true", "1", "y")
        elif k == "add_source":
            name, _, url = v.partition("|")
            if not url.strip().startswith("http"):
                return "Say it as: Name | https://address", False
            p["sources"][name.strip()] = url.strip()
        elif k == "remove_source":
            if p["sources"].pop(v, None) is None:
                return f"No source called {v}.", False
        else:
            return "I can change interests, min_prize, top, digest_hour, travel_funded, add_source or remove_source.", False
    except ValueError:
        return "I couldn't read that value.", False
    hk.save_prefs(p)
    hk._note(p)
    return f"Saved: {k} = {v}.", True


@tool("erp_leads", "DreamForge's customer leads (businesses and people who could order custom 3D printing) and the messages to them. action list (value = a status such as drafted, approved, sent, replied: empty = the best open ones); stats; find = look for new leads now (a few minutes); add (ref = name, text = why they fit, value = their Instagram handle); draft (ref = the lead, writes a short personal message); approve (ref = the lead: admin only, the message may then be sent); sent (ref: it was sent, a follow-up is set for 3 days); replied / won / lost / skip (ref); stop (ref: they asked not to be contacted, never again); followups = sent ones with no reply yet. Nothing is ever sent without an approve. dm (ref = the approved lead, admin only, value = instagram or whatsapp, default Instagram when it has a handle) sends the approved message once: on Instagram from the company account in a browser, or to the business's published phone number on WhatsApp. One lead per call; only when an admin has just asked to send it.",
      {"action": _s("list | stats | find | add | draft | approve | dm | sent | replied | won | lost | skip | stop | followups"), "ref": _s("the lead's name or #id"),
       "text": _s("why they fit"), "value": _s("a status for list, or the Instagram handle for add")}, ("action",),
      tags=r"lead|customers?|prospect|outreach|dm|instagram|potential", acts=True, needs=r"lead|prospect|outreach|dm\b|potential customer")
def t_leads(app, action: str, ref: str = "", text: str = "", value: str = "", **kw):
    from batsy.shop import leads

    action = (action or "").lower()
    if action == "stats":
        return (", ".join(f"{k}: {v}" for k, v in leads.stats().items()) or "No leads yet."), False
    if action == "list":
        rows = leads.top(value.strip().lower() if value.strip().lower() in leads.STATUSES else "", 8)
        return ("\n\n".join(leads.line(l) for l in rows) if rows else "No leads yet. Say 'find leads now'."), False
    if action == "followups":
        rows = leads.due_followups()
        return ("\n".join(f"#{l['id']} {l['name']} {l['handle']}" for l in rows) if rows else "No follow-ups are due."), False
    if action == "find":
        import threading

        def work():
            try:
                r = leads.morning(app)
                from batsy.shop import whatsapp

                whatsapp.say(app, f"Lead search done: {r['found']} new, {r['drafted']} with a message drafted. Ask me to show the leads.")
            except Exception:
                import logging

                logging.getLogger("batsy.leads").exception("find now")

        threading.Thread(target=work, daemon=True, name="leads-now").start()
        return "Searching for leads now. It takes a few minutes, and I'll say here when it is done.", True
    if action == "add":
        try:
            l = leads.add(ref, value, why=text, source="added by " + _actor(app)["name"])
        except ValueError as e:
            return str(e), False
        return (f"{l['name']} is already a lead (#{l['id']}, {l['status']})." if l.get("existing") else f"Added lead #{l['id']}: {l['name']}."), not l.get("existing")
    lead = leads.get(ref)
    if action == "draft":
        if not lead:
            return "I don't know that lead.", False
        m = leads.draft(app, lead)
        return (f"Draft for {lead['name']}: {m}" if m else "I couldn't write that one."), bool(m)
    if action == "approve":
        erp.need_admin(_actor(app), "approve a message to a customer")
        r = leads.approve(ref)
        return r, r.startswith("Approved")
    if action == "dm":
        erp.need_admin(_actor(app), "send a message to a customer")
        r = leads.send(app, ref, value)
        return r, r.startswith("Sent")
    if action in ("sent", "replied", "won", "lost", "skip", "stop"):
        return leads.setstatus(ref, action, text), True
    return "I can list, stats, find, add, draft, approve, sent, replied, won, lost, skip, stop or followups.", False


@tool("erp_customer_reply", "Reply to a WEBSITE CUSTOMER on WhatsApp, from DreamForge's number: 'tell him it will be ready tomorrow', 'reply to Vineet: ...'. When a customer writes to Batsy privately she only reports it in the company group and never answers; this is how an admin makes her answer. ref = the order code (PD-2612-004) or the customer's name; empty = the customer who wrote last. text = the exact message to send, in the shop's voice (polite, short, no promises the team has not made). When Batsy has just drafted an answer to the customer in this chat and someone says 'send it' / 'yes', send THAT draft with this tool: writing it back into the group does not reach the customer. The team (admin and staff); one customer per call; only when someone on the team just asked to reply.",
      {"ref": _s("order code or customer name; empty = the last customer who wrote"), "text": _s("the message to send")}, ("text",),
      tags=r"customer|tell (him|her|them)|reply|answer|say", acts=True, needs=r"\b(tell|say|reply|answer|message|text|inform|let|send|yes|yeah|yep|ok|okay|go ahead|do it|confirm)\b")
def t_customer_reply(app, text: str, ref: str = "", **kw):
    from batsy.shop import weborders

    if _actor(app).get("role") not in ("admin", "staff"):
        raise erp.Denied("Only the team can message a customer.")
    r = weborders.reply(app, ref, text)
    return r, r.startswith("Sent")


@tool("erp_sendfile", "Send a file into the company group: an order's invoice PDF ('send Henrita's invoice in the group': what = invoice Henrita), 'send the slicer presets' (what = presets, or process presets / filament presets), a timelapse ('the Left Horn timelapse', 'the latest timelapse'), or the shop's order files ('the gcode for the Face Shell', 'the stl of the right horn'), or a live camera picture of the print ('the latest image / photo of the print', what = 'photo of the print'; this is a picture, NOT a timelapse video). Only those: never any other file on the machine. The file is posted in the group with the reply; say in one line what is being sent.",
      {"what": _s("what to send: presets | a timelapse by name | a gcode/stl by part name | invoice <customer or order code>")}, ("what",),
      tags=r"send|share|post|presets?|profiles?|gcode|stl|timelapse|video|file|image|photo|picture|pull up", acts=True, needs=r"send|sen\b|share|post|invoice|in the (?:group|room)")
def t_sendfile(app, what: str, **kw):
    from batsy.shop import sendfile

    got = sendfile.pick(what)
    if isinstance(got, str):
        return got, False
    if acting.files is None:   # by voice or in the app: posted into the group straight away
        from pathlib import Path

        from batsy.config import DATA_DIR
        from batsy.shop import whatsapp

        out = DATA_DIR / "outbox"
        out.mkdir(exist_ok=True)
        f = out / got["name"]
        f.write_bytes(got["data"])
        ok = whatsapp.send_file_to(app, "", f, caption=got["name"])
        return (f"Posted {got['about']} in the group.", True) if ok else ("I couldn't post it in the group right now.", False)
    acting.files.append(sendfile.payload(got))
    return f"Posting {got['about']} in the group.", True


@tool("erp_instagram", "DreamForge's Instagram account (dreamforgetech): is it connected, and its DM inbox. action inbox = the DMs waiting for OUR reply that look like orders or questions (story mentions/replies, photos, small talk and promos are left out; Instagram has no opened/unopened flag); status = is the account connected. Reading only: it never sends a message.",
      {"action": _s("inbox | status")}, ("action",),
      tags=r"insta|instagram|dms?\b|direct messages?|inbox", acts=False, needs=r"insta|\bdms?\b")
def t_instagram(app, action: str = "inbox", **kw):
    from batsy.shop import instagram

    if (action or "").lower() == "status":
        s = instagram.status()
        return (f"Instagram is connected as {s['username']} ({s['expires_in_days']} days left on the token)." if s.get("connected")
                else f"Instagram isn't connected: {s.get('reason')}."), False
    d, scanning = instagram.waiting()
    if d is None:
        return "I'm going through the Instagram inbox now (about 3 minutes, it's 100+ conversations). Ask me again shortly.", False
    w = d["waiting"]
    keep = [r for r in w if instagram.worth_answering(r["text"]) == "order"]
    skipped = len(w) - len(keep)
    head = (f"{len(keep)} Instagram DMs look like orders or questions and are waiting for our reply. I left out {skipped} others "
            f"(story mentions and replies, photos, small talk, promos). Instagram doesn't say which are opened.")
    if not keep:
        return "No order-type Instagram DMs are waiting for a reply. " + head.split(". ", 1)[1], False
    lines = [head + (" (refreshing the list now)" if scanning else "")]
    for r in keep[:10]:
        lines.append(f"- @{r['user']}: {r['text'][:90]} [{r['at'][:10]}]")
    if len(keep) > 10:
        lines.append(f"...and {len(keep) - 10} more.")
    return "\n".join(lines), False
