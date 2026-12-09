"""What you're talking about right now, so "it", "the file", "the print", "him" mean something.

Batsy's old routing had no memory of the subject: "resize the file to 80mm" went to a PDF from last month because only
"it / the model" meant the model. Here each kind of thing (a model, an order, a person, a tracker, a print) has a most
recent one, with the time it last came up, derived from what Batsy actually did and heard (the last slice, the last call,
the orders it touched, names in the last sentences), not from a second bookkeeping that could drift.

  refresh(app)            update from the live sources (cheap; called per request)
  note(app, text)         names in what was just said become the subject (a person, a tracker, an order)
  recent(app)             [(kind, label, how long ago, detail)] newest first
  resolve(app, kind)      the thing "it / that / the file" most likely means, or None
  block(app)              the prompt lines: "Talking about: ..."
"""
import json
import logging
import re
import time
from pathlib import Path

log = logging.getLogger("batsy.focus")
KINDS = ("model", "print", "order", "person", "tracker", "mail", "file")
WORDS = {  # what the words in a request point at
    "model": r"\b(?:model|stl|3mf|slice|sliced|resize|scale|print it|the file|that file|this file|object|piece|part)\b",
    "order": r"\b(?:order|delivered|deliver|quote|invoice|customer|paid|owed)\b",
    "person": r"\b(?:him|her|them|he|she|call (?:him|her|them)|tell (?:him|her|them))\b",
    "tracker": r"\b(?:deadline|application|hackathon|tracker|tracking)\b",
}


def _ago(t: float) -> str:
    s = max(0, time.time() - t)
    return "just now" if s < 90 else f"{round(s / 60)} min ago" if s < 5400 else f"{round(s / 3600)} h ago" if s < 172800 \
        else f"{round(s / 86400)} days ago"


def _state(app) -> dict:
    st = getattr(app, "_focus", None)
    if st is None:
        st = app._focus = {"person": None, "tracker": None, "said": []}
    return st


def _model(app):
    """The model in play: the last slice (what's sliced and ready), else the last file touched."""
    try:
        from batsy import printagent

        last = printagent.recall()
        if last and last.get("model") and Path(last["model"]).exists():
            r = last.get("result") or {}
            g = Path(last.get("gcode") or r.get("gcode") or "")
            t = g.stat().st_mtime if g.name and g.exists() else Path(last["model"]).stat().st_mtime
            name = re.sub(r"\.(stl|3mf|obj)$", "", Path(last["model"]).name, flags=re.I)
            bits = [f"{last.get('process')}" if last.get("process") else "", r.get("time") or "",
                    f"{round(r['grams'])} g" if r.get("grams") else ""]
            return ("model", name, t, "sliced: " + ", ".join(b for b in bits if b), {"path": last["model"]})
    except Exception as e:
        log.debug("focus model: %s", e)
    lf = getattr(app, "last_file", None)
    if lf and Path(lf).exists():
        return ("file", Path(lf).name, Path(lf).stat().st_mtime, "", {"path": str(lf)})
    return None


def _print() -> tuple | None:
    from batsy.config import DATA_DIR

    try:
        st = json.loads((DATA_DIR / "print_status.json").read_text())
        name = (st.get("job") or "").split(" · ")[0]
        if not name:
            return None
        word = {"printing": "printing", "paused": "paused", "done": "finished", "cancelled": "stopped", "failed": "failed"}.get(
            st.get("state"), st.get("state") or "")
        pct = round(100 * (st.get("line") or 0) / st["total"]) if st.get("total") else 0
        return ("print", name, st.get("finished") or st.get("t") or time.time(), f"{word}" + (f" {pct}%" if word == "printing" else ""), {})
    except (OSError, ValueError):
        return None


def _order() -> tuple | None:
    try:
        from batsy.shop import db

        o = db.one("SELECT o.id, o.title, o.status, o.updated, c.name AS cust FROM orders o LEFT JOIN customers c "
                   "ON c.id = o.customer_id WHERE o.status != 'cancelled' ORDER BY o.updated DESC LIMIT 1")
        if o:
            return ("order", o["title"].replace(" turned", ""), o["updated"] or 0,
                    f"{o['status']}" + (f", for {o['cust']}" if o["cust"] else ""), {"id": o["id"]})
    except Exception as e:
        log.debug("focus order: %s", e)
    return None


def _person(app) -> tuple | None:
    st = _state(app)
    if st["person"]:
        return ("person", st["person"][0], st["person"][1], "", {})
    lc = getattr(app, "last_call", None)
    if lc and lc.get("name"):
        return ("person", lc["name"], time.time() - 600, "last called", {"num": lc.get("num")})
    return None


def refresh(app) -> list[tuple]:
    st = _state(app)
    out = [x for x in (_model(app), _print(), _order(), _person(app)) if x]
    if st["tracker"]:
        out.append(("tracker", st["tracker"][0], st["tracker"][1], "", {}))
    return sorted(out, key=lambda x: -x[2])


def note(app, text: str) -> None:
    """Names in what was just said (a person, a tracker, an order) become the subject."""
    st = _state(app)
    low = text.lower()
    try:
        from batsy import tracker

        for t in tracker.active():
            toks = [w for w in re.findall(r"[a-z]{4,}", t["name"].lower())]
            if toks and sum(w in low for w in toks) >= min(2, len(toks)):
                st["tracker"] = (t["name"], time.time())
    except Exception:
        pass
    try:
        from batsy.shop import db

        for c in db.q("SELECT name FROM customers"):
            if c["name"] and re.search(rf"\b{re.escape(c['name'].split()[0].lower())}", low):
                st["person"] = (c["name"], time.time())
    except Exception:
        pass
    try:
        from batsy import phonecall

        for f in sorted((Path.home() / ".local/share/batsy/calls").glob("*.json"), key=lambda p: -p.stat().st_mtime)[:12]:
            nm = json.loads(f.read_text()).get("name") or ""
            if nm and nm != "Jonathan" and re.search(rf"\b{re.escape(nm.split()[0].lower())}\b", low):
                st["person"] = (nm, time.time())
    except Exception:
        pass


def recent(app) -> list[tuple]:
    return [(k, label, _ago(t), detail) for k, label, t, detail, _ in refresh(app)]


def resolve(app, kind: str):
    """The (label, extra) of the newest thing of this kind ('model' also takes a recent file), or None."""
    for k, label, t, detail, extra in refresh(app):
        if k == kind or (kind == "model" and k == "file"):
            return label, {**extra, "detail": detail, "ago": _ago(t)}
    return None


def block(app, limit: int = 420) -> str:
    rows = recent(app)
    if not rows:
        return ""
    return "Talking about (newest first; 'it', 'the file', 'him' mean these): " + "; ".join(
        f"{k} '{label}' ({ago}{', ' + d if d else ''})" for k, label, ago, d in rows)[:limit]
