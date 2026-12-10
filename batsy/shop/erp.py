"""The seam between Batsy and PrintDesk Pro (the ERP): identity mapping, receipts, confirmations, audit.

Who owns what when both sides store a value (the ERP is Supabase `orders`, reached through PrintDesk's gateway):

  order record (customer, item, due date, notes) ... the ERP is authoritative; Batsy mirrors it when linked
  agreed price (quoted_price) ...................... the ERP's once set; Batsy only proposes (never overwrites a price
                                                     the customer already has: link() imports it as price_override)
  shared price list (pricing_rates) ................ the ERP; Batsy reads it every 5 minutes
  products, social calendar, SupplyGuard ........... the ERP
  model files, slicer settings/output, jobs, runs .. Batsy
  order status ..................................... business states: the ERP for unlinked orders; for linked orders
                                                     Batsy owns the production states (printing, ready) and writes them back
  production_cost, filament_grams, print_hours ..... Batsy (from slices and real runs), written back
  failed_prints .................................... both: Batsy's entries carry `batsy_run`; the team's are kept, and
                                                     one that duplicates a Batsy run is marked, not counted twice
  payments (paid) .................................. Batsy only: the ERP has no payment column. Recording a payment
                                                     is bookkeeping; collecting money needs a configured provider.

Identifiers: the ERP's order id is a UUID (string), Batsy's is a number. `erp_links` is the only place that joins them.
Part, job and run ids are Batsy's own and are never the order id.
"""
import hashlib
import json
import re
import secrets
import threading
import time
import uuid

from batsy.shop import db

STATES = ("drafted", "awaiting_approval", "queued", "accepted", "completed", "failed")
OK_STATES = ("completed", "accepted", "queued", "drafted", "awaiting_approval")
CONFIRM_TTL = 180
_lock = threading.RLock()
_ctx: dict = {}  # what "it" / "that bracket" means: the last order or job talked about


class Denied(Exception):
    pass


# --- receipts -------------------------------------------------------------------------------------------------------
def receipt(state: str, say: str, record=None, source: str = "batsy", issues=None, cid: str = "", **extra) -> dict:
    """What every action returns, to the voice and the web alike. `state` is the truth: a model's words are not."""
    assert state in STATES, state
    return {"state": state, "say": say, "record": record, "source": source, "issues": list(issues or []),
            "cid": cid or new_cid(), **extra}


def new_cid() -> str:
    return uuid.uuid4().hex[:12]


def spoken(r: dict) -> tuple[str, bool]:
    """(text, did-it-act) for the voice tools: the state is named in words, so 'queued' is never heard as 'done'."""
    lead = {"drafted": "Drafted, not sent: ", "awaiting_approval": "Needs your OK: ", "queued": "Queued: ",
            "accepted": "Accepted, not finished yet: ", "completed": "", "failed": "Failed: "}[r["state"]]
    tail = (" Open issues: " + "; ".join(map(str, r["issues"]))) if r["issues"] else ""
    return lead + r["say"] + tail, r["state"] in ("completed", "accepted", "queued")


# --- audit (never credentials) --------------------------------------------------------------------------------------
_SECRET = re.compile(r"token|secret|key|password|authorization|service_role", re.I)


def redact(x):
    if isinstance(x, dict):
        return {k: ("***" if _SECRET.search(str(k)) and not str(k).startswith("idem") else redact(v)) for k, v in x.items()}
    if isinstance(x, list):
        return [redact(v) for v in x]
    return x


def audit(actor: str, kind: str, target: str, outcome: str, cid: str, detail=None) -> None:
    text = f"[{cid}] {outcome}" + (f" {json.dumps(redact(detail), default=str)[:300]}" if detail else "")
    db.event(actor, kind, text, target)


# --- who is asking ----------------------------------------------------------------------------------------------------
def person(name: str = "Jonathan", role: str = "admin") -> dict:
    return {"name": name, "role": role}


def need_admin(p: dict, what: str) -> None:
    if p.get("role") != "admin":
        raise Denied(f"Only the admin can {what}.")


# --- confirmations bound to the exact operation -------------------------------------------------------------------------
def digest(op: str, params: dict) -> str:
    return hashlib.sha256(json.dumps([op, params], sort_keys=True, default=str).encode()).hexdigest()


def ask(op: str, params: dict, actor: dict, summary: str, cid: str = "") -> dict:
    """Nothing happens yet: a token that is good for this operation with these parameters, for this person, once."""
    tok = secrets.token_urlsafe(9)
    db.run("INSERT INTO confirmations (token, op, digest, actor, summary, expires) VALUES (?,?,?,?,?,?)",
           (tok, op, digest(op, params), actor["name"], summary, time.time() + CONFIRM_TTL))
    return receipt("awaiting_approval", f"{summary} Say or send confirm to go ahead.", cid=cid, confirm_token=tok,
                   confirm=summary, op=op)


def redeem(token: str, op: str, params: dict, actor: dict) -> str | None:
    """None when the token is valid for exactly this; else why not. Single use."""
    with _lock:
        r = db.one("SELECT * FROM confirmations WHERE token = ?", (token or "",))
        if not r:
            return "That confirmation isn't known."
        if r["used"]:
            return "That confirmation was already used."
        if r["expires"] < time.time():
            return "That confirmation expired: ask again."
        if r["actor"] != actor["name"]:
            return "That confirmation belongs to someone else."
        if r["op"] != op or r["digest"] != digest(op, params):
            return "What you're confirming changed since it was shown: ask again."
        db.run("UPDATE confirmations SET used = ? WHERE token = ?", (time.time(), token))
        return None


def confirmed(op: str, params: dict, actor: dict, summary: str, token: str | None, cid: str = ""):
    """Gate: returns a receipt to hand back (ask or refusal) or None to proceed."""
    if not token:
        return ask(op, params, actor, summary, cid)
    why = redeem(token, op, params, actor)
    return receipt("failed", why, cid=cid) if why else None


def idempotent(key: str | None, fn):
    """The same request twice (a retry after a timeout) gives the first answer, not a second action."""
    if not key:
        return fn()
    with _lock:
        hit = db.one("SELECT result FROM idem WHERE key = ?", (key,))
        if hit:
            r = json.loads(hit["result"])
            r["duplicate"] = True
            return r
        r = fn()
        if r.get("state") in ("completed", "accepted", "queued"):
            db.run("INSERT OR REPLACE INTO idem (key, result, t) VALUES (?,?,?)", (key, json.dumps(r, default=str), time.time()))
        return r


# --- the order id mapping ------------------------------------------------------------------------------------------------
def register_link(erp_id: str, order_id: int) -> None:
    db.run("INSERT OR IGNORE INTO erp_links (erp_id, order_id, linked) VALUES (?,?,?)", (str(erp_id), order_id, time.time()))


def erp_id_of(order_id: int) -> str | None:
    r = db.one("SELECT erp_id FROM erp_links WHERE order_id = ?", (order_id,))
    if r:
        return r["erp_id"]
    o = db.get("orders", order_id)
    if o and o.get("external_id"):
        register_link(o["external_id"], order_id)  # older links (before the table) are picked up here
        return o["external_id"]
    return None


def order_of(erp_id: str) -> int | None:
    r = db.one("SELECT order_id FROM erp_links WHERE erp_id = ?", (str(erp_id),))
    if r:
        return r["order_id"]
    o = db.one("SELECT id FROM orders WHERE external_id = ?", (str(erp_id),))
    if o:
        register_link(erp_id, o["id"])
        return o["id"]
    return None


def link(row: dict, who: str) -> dict:
    """The Batsy order for an ERP order, made exactly once however many times, or from however many threads."""
    from batsy.shop import sync

    with _lock:
        o = sync.link(row, who)
        register_link(str(row["id"]), o["id"])
        return o


# --- "Rehaan's order", "that bracket" ------------------------------------------------------------------------------------
_NOISE = re.compile(r"\b(the|my|our|order|orders|for|of|job|one|please|that|this)\b|'s\b", re.I)
_IT = re.compile(r"^\s*(it|that|that one|this|this one|the last one|same|same one)?\s*$", re.I)


def remember(kind: str, rid) -> None:
    _ctx[kind] = rid


def resolve_order(ref: str, active_only: bool = False) -> dict:
    """{'match': order} | {'choices': [...]} | {'none': True}. Several matches are never guessed between."""
    from batsy.shop import _fuzz as fuzz

    ref = (ref or "").strip()
    if _IT.match(ref):
        oid = _ctx.get("order")
        o = db.get("orders", oid) if oid else None
        return {"match": o} if o else {"none": True}
    low = ref.lower()
    code = re.search(r"pd-\d{4}-\d{3}", low)
    if code:
        o = db.one("SELECT * FROM orders WHERE lower(code) = ?", (code.group(0),))
        if o:
            remember("order", o["id"])
            return {"match": o}
    if re.fullmatch(r"[0-9a-f-]{32,36}", low):
        oid = order_of(low)
        if oid:
            remember("order", oid)
            return {"match": db.get("orders", oid)}
    key = _NOISE.sub(" ", low).split()
    key = " ".join(key)
    rows = db.q("SELECT o.*, coalesce(c.name,'') AS cust FROM orders o LEFT JOIN customers c ON c.id = o.customer_id"
                + (" WHERE o.status NOT IN ('delivered','cancelled')" if active_only else ""))
    scored = []
    for r in rows:
        text = f"{r['title'] or ''} {r['cust']} {r['code']}".lower()
        s = fuzz.token_set_ratio(key, text) if key else 0
        first = (r["cust"] or "x").split()[0].lower()
        if key and first in key.split():
            s = max(s, 90)
        if s >= 80:
            scored.append((s, r))
    scored.sort(key=lambda t: (-t[0], -t[1]["id"]))
    if not scored:
        return {"none": True}
    top = [r for s, r in scored if s >= scored[0][0] - 5]
    if len(top) == 1:
        remember("order", top[0]["id"])
        return {"match": top[0]}
    return {"choices": [{"id": r["id"], "code": r["code"], "title": r["title"], "customer": r["cust"], "status": r["status"]}
                        for r in top[:6]]}


def pick(ref: str, active_only: bool = False):
    """(order, None) or (None, receipt to return): the disambiguation question is a receipt too."""
    r = resolve_order(ref, active_only)
    if "match" in r:
        return r["match"], None
    if "choices" in r:
        names = "; ".join(f"{c['code']} {c['title']} ({c['customer'] or 'no name'})" for c in r["choices"])
        return None, receipt("failed", f"Which one? {names}", record={"choices": r["choices"]}, issues=["ambiguous"])
    return None, receipt("failed", f"I can't find an order matching '{ref}'.", issues=["not_found"])
