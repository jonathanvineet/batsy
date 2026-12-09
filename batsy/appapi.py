"""The few endpoints the new app (batsy/app_ui) needs that the old ones didn't give.

  GET  /api/needs          what needs him: questions waiting for a yes/no, what Batsy kept for him while he was away, the
                           calls it will make, callers waiting for an answer, orders ready to deliver, the nearest deadline
  POST /api/needs          {"action": "answer", "id": "app" | <n>, "yes": true|false}   (a card's Yes / No)
                           {"action": "heard"}                                           (the unheard list: read)
  GET  /api/convo          older chat: ?before=<id>&limit=40 (/api/conversation only goes forward)
  GET  /api/calls          scheduled calls, callers waiting, and the history with summaries and transcripts
  POST /api/calls          {"action": "cancel", "t": <the call's time>}

Same auth as the rest of the phone API (the caller checks the token first).
"""
import json
import logging
import time
from urllib.parse import parse_qs, urlparse

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.appapi")


def _convo_rows(hub, before: int, limit: int) -> list[dict]:
    from batsy.memory_store import get_store

    st = get_store()
    with st.lock:
        rows = st.db.execute("SELECT id, t, source, user, reply FROM exchanges WHERE id < ? ORDER BY id DESC LIMIT ?",
                             (before, max(1, min(limit, 200)))).fetchall()
    via = {"voice": "voice", "typed": "typed", "phone": "phone", "web": "website", "skill": "voice", "routine": "routine",
           "alert": "batsy"}
    msgs = []
    for r in rows[::-1]:
        if r["user"]:
            msgs.append({"id": r["id"], "t": r["t"], "who": "you", "text": r["user"], "via": via.get(r["source"], r["source"] or "")})
        if r["reply"]:
            msgs.append({"id": r["id"], "t": r["t"], "who": "bot", "text": r["reply"],
                         "via": "announced" if r["source"] == "alert" else via.get(r["source"], r["source"] or "")})
    return msgs


def needs(hub) -> dict:
    app = hub.app
    out = {"asks": [], "unheard": [], "calls": [], "followups": [], "ready": [], "deadline": None}
    req = getattr(app, "confirm_request", None)
    if req and not req["done"].is_set():
        out["asks"].append({"id": "app", "question": req["question"], "t": req.get("t") or time.time(), "free": bool(req.get("free"))})
    try:
        from batsy import web

        for cid, it in list(web.CONFIRMS._items.items()):
            out["asks"].append({"id": cid, "question": it["question"], "t": it["t"]})
    except Exception:
        pass
    try:
        from batsy import missed

        out["unheard"] = [{"t": x["t"], "kind": x["kind"], "text": x["text"]} for x in missed.pending()]
    except Exception:
        pass
    try:
        from batsy import phonecall

        out["calls"] = [{"t": c["t"], "name": c["name"] or c["num"], "purpose": c["purpose"]} for c in phonecall._scheduled()]
        out["followups"] = [{"t": f["t"], "name": f["name"] or f["num"], "question": f["question"]} for f in phonecall._followups()]
    except Exception:
        pass
    try:
        from batsy.shop import db

        out["ready"] = [{"title": r["title"].replace(" turned", ""), "customer": r["cust"], "price": r["price_override"] or r["price"]}
                        for r in db.q("SELECT o.title, o.price, o.price_override, c.name AS cust FROM orders o "
                                      "LEFT JOIN customers c ON c.id = o.customer_id WHERE o.status = 'ready' ORDER BY o.id")]
    except Exception:
        pass
    try:
        from batsy import tracker

        best = None
        for t in tracker.active():
            if t.get("kind") == "project":
                continue
            s = tracker.status(t)
            if s.get("round") and s.get("left_s") is not None and s["left_s"] > 0 and (best is None or s["left_s"] < best["left_s"]):
                best = {"name": t["name"], "what": s["round"]["what"], "when": s["round"]["when"], "left_s": s["left_s"]}
        out["deadline"] = best
    except Exception:
        pass
    return out


def calls(hub) -> dict:
    from batsy import phonecall

    hist = []
    d = DATA_DIR / "calls"
    for f in sorted(d.glob("*.json"), key=lambda p: -p.stat().st_mtime)[:40] if d.exists() else []:
        try:
            c = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        hist.append({"file": f.name, "t": f.stat().st_mtime, "name": c.get("name") or c.get("number"), "number": c.get("number"),
                     "purpose": c.get("purpose") or "", "seconds": c.get("seconds", 0), "summary": c.get("summary") or "",
                     "said": c.get("said") or []})
    return {"scheduled": [{"t": c["t"], "name": c["name"] or c["num"], "num": c["num"], "purpose": c["purpose"]}
                          for c in phonecall._scheduled()],
            "followups": [{"t": f["t"], "name": f["name"] or f["num"], "question": f["question"]} for f in phonecall._followups()],
            "history": hist}


def get(h, hub) -> bool:
    """True if the path was ours (and answered)."""
    u = urlparse(h.path)
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    if u.path == "/api/needs":
        h._send(200, needs(hub))
    elif u.path == "/api/convo":
        h._send(200, {"messages": _convo_rows(hub, int(q.get("before", 1 << 40)), int(q.get("limit", 40)))})
    elif u.path == "/api/calls":
        h._send(200, calls(hub))
    else:
        return False
    return True


def post(h, hub, body: dict) -> bool:
    path = urlparse(h.path).path
    if path == "/api/needs":
        act = body.get("action")
        if act == "answer":
            yes = bool(body.get("yes"))
            if body.get("id") == "app":
                ok = hub.app.answer_pending(str(body.get("text") or "").strip() or ("yes" if yes else "no"))
            else:
                from batsy import web

                ok = web.CONFIRMS.answer(int(body.get("id") or 0), yes)
            h._send(200, {"ok": bool(ok), "say": "Got it." if ok else "That question has already been answered."})
        elif act == "heard":
            from batsy import missed

            missed.mark_heard()
            h._send(200, {"ok": True})
        else:
            h._send(400, {"ok": False, "say": f"Unknown action {act}"})
    elif path == "/api/calls":
        if body.get("action") == "cancel":
            from batsy import phonecall

            t = float(body.get("t") or 0)
            items = phonecall._scheduled()
            keep = [c for c in items if abs(c["t"] - t) > 1]
            phonecall._save_scheduled(keep)
            h._send(200, {"ok": len(keep) != len(items), "say": "Cancelled." if len(keep) != len(items) else "That call isn't scheduled any more."})
        else:
            h._send(400, {"ok": False, "say": "Unknown action"})
    else:
        return False
    return True
