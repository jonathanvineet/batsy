"""SupplyGuard: the ERP's supply-risk service, reached at /api/agent/v1 on the site (read-only key for reports, a separate
write key for events, an Idempotency-Key on every write).

STATE OF THIS REPOSITORY (2026-12-10): neither printdesk-pro's main branch nor Batsy contains the Agent API or its
migration, and no spec was supplied. So this is a client built to the described surface, with the endpoint paths in ONE
table (PATHS) to correct when the real API is in front of us, and every call reports "not available" cleanly when the API
or its tables aren't there. It has been tested only against a fake server.

Material inventory (SupplyGuard) and Batsy's spools are different records. They are only connected through an explicit
mapping you set (`supply_spool_map`: {"<spool id>": "<SupplyGuard material id>"}); with no mapping, a finished print
reports a missing-mapping issue instead of guessing.
"""
import json
import os
import urllib.error
import urllib.request
import uuid

from batsy.shop import db, erp
from batsy.shop.erp import receipt

CFG = db.HOME / "supplyguard.json"
BASE = "/api/agent/v1"
PATHS = {"context": "/context", "at_risk": "/orders/at-risk", "shortages": "/materials/shortages",
         "suppliers": "/suppliers/reliability", "recovery": "/recovery-options", "events": "/events"}
EVENTS = ("order.created", "order.updated", "inventory.received", "inventory.adjusted", "consumption.recorded",
          "supplier.delayed", "purchase_order.created", "purchase_order.received")
READS = {"context", "at_risk", "shortages", "suppliers", "recovery"}


def config() -> dict:
    c = {}
    try:
        c = json.loads(CFG.read_text())
    except (OSError, ValueError):
        pass
    return {"url": (os.environ.get("SUPPLYGUARD_URL") or c.get("url") or "").rstrip("/"),
            "read_key": os.environ.get("SUPPLYGUARD_READ_KEY") or c.get("read_key") or "",
            "write_key": os.environ.get("SUPPLYGUARD_WRITE_KEY") or c.get("write_key") or ""}


def _http(method: str, url: str, headers: dict, body: dict | None = None) -> tuple[int, dict]:
    """Replaced in tests."""
    req = urllib.request.Request(url, method=method, headers={**headers, "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


def _unavailable(code: int, body: dict) -> str | None:
    text = json.dumps(body).lower()
    if code in (404, 501) or "does not exist" in text or "migration" in text:
        return "SupplyGuard's Agent API or its database migration isn't installed on the site yet."
    if code in (401, 403):
        return "SupplyGuard rejected the key (wrong key, or a read-only key used for a write)."
    return None


def status(app=None, actor=None, **_):
    c = config()
    miss = [k for k in ("url", "read_key") if not c[k]]
    if miss:
        return receipt("failed", f"SupplyGuard isn't configured (missing {', '.join(miss)}). Reads need SUPPLYGUARD_URL and a read-only key; writes need a separate write key.",
                       issues=[f"missing_{m}" for m in miss])
    code, body = _http("GET", c["url"] + BASE + PATHS["context"], {"Authorization": f"Bearer {c['read_key']}"})
    why = _unavailable(code, body)
    if why:
        return receipt("failed", why, issues=["not_installed" if code in (404, 501) else "auth"], record={"http": code})
    return receipt("completed", "SupplyGuard is reachable.", record={"write_enabled": bool(c["write_key"]), "context": body}, source="supplyguard")


def read(app, actor, what: str = "context", **q):
    if what not in READS:
        return receipt("failed", f"SupplyGuard reads: {', '.join(sorted(READS))}.")
    c = config()
    if not c["url"] or not c["read_key"]:
        return status()
    qs = ("?" + "&".join(f"{k}={v}" for k, v in q.items())) if q else ""
    code, body = _http("GET", c["url"] + BASE + PATHS[what] + qs, {"Authorization": f"Bearer {c['read_key']}"})
    why = _unavailable(code, body)
    if why:
        return receipt("failed", why, issues=["supplyguard_unavailable"], record={"http": code})
    items = body.get("data", body.get("items", body))
    n = len(items) if isinstance(items, list) else None
    return receipt("completed", f"SupplyGuard {what.replace('_', ' ')}" + (f": {n} items." if n is not None else "."), record=items, source="supplyguard")


def event(app, actor, type: str = "", data: dict | None = None, key: str = "", **_):
    """A typed event to SupplyGuard. The same key twice is one event (the service dedupes on it; so do we)."""
    if type not in EVENTS:
        return receipt("failed", f"Event types: {', '.join(EVENTS)}.")
    c = config()
    if not c["url"] or not c["write_key"]:
        return receipt("failed", "Sending events needs SupplyGuard's write key (the read-only key can't write).", issues=["missing_write_key"])
    key = key or uuid.uuid4().hex

    def go():
        code, body = _http("POST", c["url"] + BASE + PATHS["events"], {"Authorization": f"Bearer {c['write_key']}", "Idempotency-Key": key},
                           {"type": type, "data": data or {}})
        why = _unavailable(code, body)
        if why:
            return receipt("failed", why, issues=["supplyguard_unavailable"])
        if code >= 300:
            return receipt("failed", f"SupplyGuard refused the event ({code}).", record=body)
        return receipt("accepted", f"SupplyGuard accepted {type} (key {key[:8]}); its risk figures update on its side.", record=body, source="supplyguard")
    return erp.idempotent(f"sg:{key}", go)


def consumption_for_run(run: dict) -> dict:
    """A finished Batsy run -> the consumption event, if (and only if) the spool is mapped to a SupplyGuard material."""
    m = db.setting("supply_spool_map") or {}
    spool = db.one("SELECT id FROM spools WHERE active = 1 ORDER BY id DESC LIMIT 1")
    mat = m.get(str(spool["id"])) if spool else None
    if not mat:
        return receipt("failed", "No SupplyGuard material is mapped to the active spool, so I didn't report consumption.", issues=["no_mapping"])
    return event(None, erp.person(), type="consumption.recorded", key=f"run-{run['id']}",
                 data={"material_id": mat, "grams": run.get("grams"), "run": run["id"], "order": run.get("order_id")})


def report_run(rid: int) -> None:
    """Called when a run ends (jobs.close): consumption to SupplyGuard, in the background, best effort. Does nothing unless
    SupplyGuard has a write key AND the active spool is mapped to one of its materials. A print never waits on this."""
    import threading

    if not config()["write_key"]:
        return
    run = db.get("runs", rid)
    if run and run.get("grams"):
        threading.Thread(target=consumption_for_run, args=(run,), daemon=True, name="supplyguard-consumption").start()
