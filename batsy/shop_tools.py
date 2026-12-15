"""The company's ERP surface as voice/text tools. Seven tools with an `action` each: the model's list stays short.
Every tool returns the receipt's honest state in words (drafted / needs your OK / queued / accepted / failed) via erp.spoken,
and 'completed' only when the system of record confirmed it."""
import json
import re
import threading

from batsy.cortex_tools import _s, tool
from batsy.shop import erp, ops

WORDS = (r"order|orders|quote|quotes|slice|reslice|print|printing|queue|printer|job|deliver|paid|payment|owe|owed|invoice|customer|"
         r"profit|revenue|dashboard|supply|shortage|supplier|purchase|material|spool|website|product|listing|instagram|reel|"
         r"post|caption|hashtag|calendar|story|carousel|confirm|approve|reprint|filament|stl|expense|rates?|erp|dreamforge|printdesk")


class _As(threading.local):
    actor: dict | None = None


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


@tool("erp_orders", "DreamForge orders. action: find|create|edit|group|link|status|deliver|cancel|delete|balance|pay|collect|confirm. group = merge several orders into one for one customer (ref = the order codes or names, comma-separated; text = customer name; extra = title; amount = one agreed price for the lot). pay RECORDS a payment received; collect needs a payment provider. Dangerous steps ask for confirm first.",
      COMMON, ("action",), tags=WORDS, acts=True, needs=WORDS)
def t_orders(app, action: str, ref: str = "", text: str = "", amount: float = 0, when: str = "", confirm: bool = False, extra: str = "", **kw):
    m = {"find": {}, "create": {"customer": ref, "title": text, "due": when}, "edit": {"notes": text} if text else {},
         "pay": {"amount": amount}, "status": {"status": text}}.get(action, {})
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
