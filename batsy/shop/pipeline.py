"""The order pipeline's safety net: one place that makes every route (the website, PrintDesk, WhatsApp, a file from the Mac,
voice, the app's "Print it", a restart in the middle of a print) end up in the same state.

Every route already creates orders/parts/jobs/runs through jobs.py and quote.py. What went wrong, again and again, was at the
EDGES: a slice that died with a restart and stayed "slicing" for ever; a print started from the app that matched nothing, so
the order said "printing"/"quote" for ever; a failed job whose reprint was started by hand and never linked; an order status
set by one path and contradicted by another. So instead of fixing each case when it shows up, `reconcile()` runs every
half-minute and brings the facts back together:

  1. a print is running that no run tracks     -> it is linked to the order's part (any open job state, even a failed one),
                                                  or tracked as a loose run (a personal print) so it is always closed and logged
  2. a part stuck "slicing" (the slice died)    -> sliced again (or finished from the G-code of the print that used it)
  3. an order whose status the jobs contradict   -> printing / confirmed / ready follow the jobs (never delivered/cancelled/quote)
  4. an open site order                          -> pushed again now and then, so the site never stays behind
  5. a model file nobody attached                -> said once in the group, with the open order that is still waiting for its
                                                  file (never attached by guessing: "@batsy that's Henrita's" does that)

It only ever repairs; it never starts a print, never messages a customer, never changes a price.
"""
import logging
from pathlib import Path
import re
import time

from batsy.shop import db, jobs, quote, sync

log = logging.getLogger("batsy.pipeline")
GENERIC = {"part", "parts", "model", "models", "plate", "print", "object", "file", "design", "custom", "default", "test"}
_last: dict = {"slice": 0.0, "push": 0.0, "loose": 0.0}
SLICE_STUCK = 8 * 60    # a slice normally takes seconds to a few minutes
PUSH_EVERY = 10 * 60
LOOSE_AFTER = 90        # seconds a print may run unclaimed before it is recorded as a personal (order-less) print


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"\b(?:turned|laid|nicee|custom)\b", "", (s or "").lower()))


def link_print(who: str = "Batsy") -> dict | None:
    """A running print that no run tracks: the open order's part it belongs to (by name), whatever state its job is in."""
    st = jobs._stream_status()
    if st.get("state") != "printing" or not st.get("gcode") or not st.get("started"):
        return None
    if db.one("SELECT id FROM runs WHERE outcome = 'printing' AND gcode = ? AND abs(started - ?) < 180", (st["gcode"], st["started"])):
        return None
    # By the print's TITLE only: the G-code's file name is "part12-<hash>.gcode", which "contains" any part called "Part"
    # (it once confirmed Karuna's order and made a second copy of it on the board). Generic part names never match.
    name = _norm(st.get("job") or Path(st["gcode"]).stem)
    best = None
    for part in db.q("SELECT p.*, o.status AS ostatus FROM parts p JOIN orders o ON o.id = p.order_id "
                     "WHERE o.status IN ('quote', 'confirmed', 'printing') ORDER BY o.updated DESC, p.id"):
        pn = _norm(part["name"])
        if len(pn) >= 5 and pn not in GENERIC and pn in name:
            best = part
            break
    if not best:
        return None
    part = best
    if part["ostatus"] == "quote":
        if jobs.customer_unnotified(part["order_id"]):  # confirming a WEBSITE order WhatsApps the customer: never as a side effect of a print
            log.info("pipeline: a print of %s is running, but its customer hasn't been told yet: not confirming the order", part["name"])
            return None
        jobs.confirm(part["order_id"], who)
    j = db.one("SELECT * FROM jobs WHERE part_id = ? AND status IN ('waiting','ready','slicing','failed','cancelled') "
               "ORDER BY id DESC LIMIT 1", (part["id"],))
    if not j:
        j = db.one("SELECT * FROM jobs WHERE part_id = ? ORDER BY id DESC LIMIT 1", (part["id"],))
        if not j or j["status"] in ("printing", "done"):
            return None
    jobs._finish_part(db.get("parts", part["id"]), st["gcode"])
    rid = db.insert("runs", job_id=j["id"], order_id=j["order_id"], plate_copies=j["per_plate"] or 1, gcode=st["gcode"],
                    started=st["started"], outcome="printing")
    db.update("jobs", j["id"], status="printing", updated=time.time())
    db.update("orders", j["order_id"], status="printing", updated=time.time())
    db.event(who, "print", f"Printing {part['name']} (started outside the queue, now tracked)", f"run:{rid}")
    sync.later(j["order_id"])
    log.info("pipeline: linked the running print %r to job %s of order %s", st.get("job"), j["id"], j["order_id"])
    return {"run": rid, "job": j["id"]}


def loose_print() -> None:
    """A print nothing claimed after a minute and a half: recorded as a personal print, so it is closed, logged and counted."""
    st = jobs._stream_status()
    if st.get("state") != "printing" or not st.get("gcode") or not st.get("started"):
        return
    if time.time() - st["started"] < LOOSE_AFTER:
        return
    if db.one("SELECT id FROM runs WHERE gcode = ? AND abs(started - ?) < 180", (st["gcode"], st["started"])):
        return
    rid = db.insert("runs", order_id=None, job_id=None, plate_copies=1, gcode=st["gcode"], started=st["started"], outcome="printing")
    db.event("batsy", "print", f"Printing {st.get('job') or st['gcode']} (no order: tracked as a personal print)", f"run:{rid}")
    log.info("pipeline: tracking %r as a print with no order", st.get("job"))


def heal_slices() -> None:
    """Parts still "slicing" long after: the slice died (a restart, the memory kill). Slice again."""
    from batsy import slicer

    if slicer._busy.locked() or time.time() - _last["slice"] < 60:
        return
    _last["slice"] = time.time()
    for p in db.q("SELECT * FROM parts WHERE status = 'slicing' AND updated < ? ORDER BY id", (time.time() - SLICE_STUCK,)):
        o = db.get("orders", p["order_id"]) or {}
        if o.get("status") in ("delivered", "cancelled"):
            db.update("parts", p["id"], status="estimated", updated=time.time())
            continue
        log.info("pipeline: slicing %s again (it was stuck)", p["name"])
        db.update("parts", p["id"], updated=time.time())
        quote.queue_slice(p["id"])
        return  # one at a time


def derive_status() -> None:
    """Open orders follow their jobs. quote (waiting for the OK), delivered and cancelled are only ever set by a person."""
    for o in db.q("SELECT * FROM orders WHERE status IN ('confirmed', 'printing', 'ready')"):
        js = db.q("SELECT status FROM jobs WHERE order_id = ? AND status != 'cancelled'", (o["id"],))
        if not js:
            continue
        sts = {j["status"] for j in js}
        want = o["status"]
        if "printing" in sts:
            want = "printing"
        elif sts == {"done"}:
            want = "ready"
        elif o["status"] == "printing":
            want = "confirmed"   # nothing is printing any more (a failed plate waits for its reprint)
        if want != o["status"]:
            log.info("pipeline: %s %s -> %s (its jobs: %s)", o["code"], o["status"], want, ", ".join(sorted(sts)))
            db.update("orders", o["id"], status=want, updated=time.time())
            db.event("batsy", "status", f"{o['code']} is {want}: that is what its jobs say", f"order:{o['id']}")
            sync.later(o["id"])


SITE_TO_LOCAL = {"ready_for_delivery": "ready", "delivered": "delivered", "cancelled": "cancelled"}


def pull_status() -> None:
    """A status a person sets on the PrintDesk board is theirs: Batsy takes it instead of pushing its own over it.
    The site differs from what Batsy last sent it (and from what Batsy holds) -> someone moved the card."""
    if time.time() - _last.get("pull", 0) < 45 or not sync.enabled():
        return
    _last["pull"] = time.time()
    for o in db.q("SELECT id, code, status, external_id FROM orders WHERE external_id IS NOT NULL AND status IN ('quote', 'confirmed', 'printing', 'ready')"):   # (a quote too: a website order handed over and moved to delivered on the board before Batsy confirmed it)
        rows = sync._req("GET", f"orders?id=eq.{o['external_id']}&select=status") or []
        site = rows[0].get("status") if rows else None
        sent = db.setting(f"sync.sent.{o['id']}")
        if not site or site == sent or site == sync.STATUS.get(o["status"]):
            continue
        want = SITE_TO_LOCAL.get(site)
        if want and want != o["status"]:
            log.info("pipeline: %s moved to %s on the site: following it", o["code"], want)
            extra = {"delivered": time.time()} if want == "delivered" else {}
            db.update("orders", o["id"], status=want, updated=time.time(), **extra)
            db.event("batsy", "status", f"{o['code']} is {want}: moved on the PrintDesk board", f"order:{o['id']}")
        db.set_setting(f"sync.sent.{o['id']}", site)  # seen: not pushed back over


def push_open() -> None:
    if time.time() - _last["push"] < PUSH_EVERY:
        return
    _last["push"] = time.time()
    for o in db.q("SELECT id FROM orders WHERE status IN ('quote', 'confirmed', 'printing', 'ready')"):
        sync.later(o["id"])


def tray(hours: float = 24) -> list:
    """Model files that arrived in the group lately and are on no order's part."""
    from batsy import colorjob

    used = {re.sub(r"[^a-z0-9]", "", str(p["file"] or "").rsplit("/", 1)[-1].lower()) for p in db.q("SELECT file FROM parts")}
    seen = set(db.setting("pipeline.tray_said", []) or [])
    out = []
    for f in colorjob.recent(hours * 60):
        key = re.sub(r"[^a-z0-9]", "", f.name.lower())
        if key in used or str(f) in seen:
            continue
        out.append(f)
    return out


def nudge_tray(app=None) -> None:
    """A new model file nobody attached: said once in the group. If exactly one open order is still waiting for its file, it is named."""
    from batsy.shop import whatsapp

    files = tray(2)
    if not files or app is None:
        return
    waiting = [o for o in db.q("SELECT o.id, o.code, c.name AS cust FROM orders o LEFT JOIN customers c ON c.id = o.customer_id "
                               "WHERE o.status = 'quote' AND NOT EXISTS (SELECT 1 FROM parts p WHERE p.order_id = o.id AND p.file != '')")]
    said = list(db.setting("pipeline.tray_said", []) or [])
    for f in files[:3]:
        if time.time() - f.stat().st_mtime < 120:
            continue   # give the sender time to tag it ("@batsy that's Henrita's file") before anything is said
        where = (f" Open orders waiting for a model: {', '.join(f'{w['cust'] or 'no name'} ({w['code']})' for w in waiting[:4])}. "
                 f"Reply to the file with \"@batsy that's <name>'s\" and I attach it." if waiting else
                 " No open order is waiting for a model: reply to it with \"@batsy new order for <name>\" or \"@batsy slice this\".")
        if whatsapp.say(app, f"{f.name} arrived and is not on any order yet.{where}"):
            said.append(str(f))
    db.set_setting("pipeline.tray_said", said[-200:])


def reconcile(app=None) -> None:
    for step in (link_print, loose_print, heal_slices, pull_status, derive_status, push_open, lambda: nudge_tray(app)):
        try:
            step()
        except Exception:
            log.exception("pipeline step failed")
