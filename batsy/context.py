"""What Batsy knows right now, as a few short lines for the local model: the facts it answers from instead of
guessing ("1 of 4 lithophanes printed, vinpa printing 39%", not "step 4 is drying").

  now(text)   the lines that matter for what was just said: always the time and what's running; the printer,
              filament, projects, deadlines, to-dos, parcels and files only when the words point at them.

Kept small on purpose (about 60-150 words): the HP reads the prompt at about 30-60 words a second, so every line
costs time before the first spoken word.
"""
import datetime as dt
import json
import logging
import re
import time

log = logging.getLogger("batsy.context")

WANTS = {
    "printer": r"print|printer|nozzle|bed|slice|sliced|layer|brim|g-?code|ender|stuck|spaghetti|done|finish|lith|pane|flute|stand",
    "filament": r"filament|spool|pla|petg|colou?r|white|black|run out|left",
    "projects": r"project|build|building|making|cube|lith|pane|box|wir|circuit|step|progress|done|finish|next",
    "deadlines": r"hackathon|deadline|due|submi|scaler|qore|chain|fest|round|event|track",
    "todo": r"to-?do|today|tomorrow|plan|remind|have to|need to|week|schedule|busy|free",
    "parcels": r"order|parcel|deliver|courier|blue ?dart|robu|amazon|arriv|ship",
    "files": r"file|sent|send|stl|step|photo|picture|pdf|karan|rehaan",
    "mail": r"mail|email|result|shortlist|select|reply|replied|wrote|message|travel|hackathon|scaler",
}


def _ago(t: float) -> str:
    s = time.time() - t
    return "just now" if s < 90 else f"{int(s // 60)} min ago" if s < 3600 else f"{int(s // 3600)} h ago" \
        if s < 86400 else dt.datetime.fromtimestamp(t).strftime("%a %d %b")


def _printer(app) -> list[str]:
    pr = getattr(app, "printer3d", None)
    if pr is None:
        return []
    s = pr.state
    if not s.get("connected"):
        return ["Printer: off or unplugged."]
    out = []
    if s.get("printing") or s.get("paused"):
        left = pr.remaining() if hasattr(pr, "remaining") else None
        out.append(f"Printer: {'paused' if s.get('paused') else 'printing'} {(s.get('job') or '').split(' · ')[0]}, "
                   f"{round(s.get('progress') or 0)}%" + (f", about {round(left / 3600, 1)} h left" if left else "")
                   + f", nozzle {round(s.get('hotend') or 0)}°, bed {round(s.get('bed') or 0)}°.")
    else:
        out.append(f"Printer: idle, nozzle {round(s.get('hotend') or 0)}°, bed {round(s.get('bed') or 0)}°.")
    try:
        from batsy.config import DATA_DIR

        # one printer, one print at a time: every print before the latest is over, and the latest is as the status
        # says ("Ratchet Bridge started ten hours ago, so it's likely finished", when the clamps after it had finished)
        st = json.loads((DATA_DIR / "print_status.json").read_text()) if (DATA_DIR / "print_status.json").exists() else {}
        if st.get("state") in ("done", "failed", "cancelled") and not (s.get("printing") or s.get("paused")):
            word = {"done": "finished", "failed": "failed", "cancelled": "was stopped"}[st["state"]]
            out.append(f"Last print: {(st.get('job') or '').split(' · ')[0]} {word} "
                       f"{_ago(st.get('finished') or st.get('t') or time.time())}.")
        h = json.loads((DATA_DIR / "prints" / "history.json").read_text())[-3:]
        older = [x for x in reversed(h) if x["job"].split(" · ")[0] != (st.get("job") or "").split(" · ")[0]]
        if older:
            out.append("Before that (all over): " + "; ".join(f"{x['job'].split(' · ')[0]} {_ago(x['t'])}" for x in older) + ".")
    except (OSError, ValueError, KeyError):
        pass
    last = getattr(app, "slice_last", None) or {}
    r = last.get("result") or {}
    if r.get("name"):
        out.append(f"Current slice (\"print it\" prints this): {r['name']}, {r.get('time', '')}, {round(r.get('grams') or 0)} g.")
    return out


def _filament() -> list[str]:
    from batsy import filament

    st = filament.status()
    if not st["spools"]:
        return []
    lo = st["loaded"]
    rest = ", ".join(f"{x['colour']} {round(x['left_g'])} g" for x in st["spools"] if not x.get("loaded"))
    return [("Filament loaded: " + (f"{lo['colour']} {lo['material']}, {round(lo['left_g'])} g left" if lo else "none marked"))
            + (f". Spares: {rest}." if rest else ".")]


def _projects(full: bool = False) -> list[str]:
    from batsy import tracker

    out = []
    for t in tracker.active():
        if t.get("kind") != "project":
            continue
        s = tracker.status(t)
        cur = next((x for x in s["steps"] if not x.get("done")), None)
        out.append(f"Project {t['name']}: {s['done']} of {s['total']} steps done"
                   + (f"; now: {cur['what']}" + (f" ({cur['progress']})" if cur.get("progress") else "") if cur else "; all done")
                   + ".")
        if full:  # the real parts and wiring: asked "what does the touch light need", it made up an ESP32 circuit
            if t.get("parts"):
                out.append(f"{t['name']} parts: {', '.join(t['parts'])}.")
            wires = tracker.connections(t.get("wiring") or "")
            if wires:
                out.append(f"{t['name']} wiring (pin to pin): " + "; ".join(wires) + ".")
    return out


def _deadlines() -> list[str]:
    from batsy import tracker

    out = []
    for t in tracker.active():
        if t.get("kind") == "project":
            continue
        s = tracker.status(t)
        if s.get("round"):
            from batsy import mail

            days = (s.get("left_s") or 0) // 86400
            when = f"{mail._when(s['round']['when'])}, " + (f"in {days} days" if days >= 2 else "less than two days away")
            out.append(f"{t['name']}: {s['round']['what']} {when}"
                       + (f"; ends {s['end']['when'][:10]}" if s.get("end") and s["end"] != s["round"] else "")
                       + (f"; done: {', '.join(t['did'])}" if t.get("did") else "") + ".")
    return out


def _todo() -> list[str]:
    from batsy.phone import Hub

    items = [x for x in Hub._coming(7) if not x.get("done")][:5]
    return ["Coming up: " + "; ".join(f"{x['text']} ({x['when']})" for x in items) + "."] if items else []


def _parcels() -> list[str]:
    from batsy import parcels

    return [f"Parcel: {p.get('item', '')[:40]} from {p['shop']}, {p.get('status')}, expected {p.get('expected')}."
            for p in parcels.cockpit()[:3]]


def _files() -> list[str]:
    from batsy import printagent

    got = printagent.just_sent(180)
    return [f"Files sent in the last 3 h: {', '.join(m.name for m in got[:6])}."] if got else []


def _mail() -> list[str]:
    from batsy import mail

    return [f"Email {_ago(r['t'])} from {r['sender'][:30]}: {(r['summary'] or r['subject'])[:140]}"
            for r in mail.recent(72, only_important=True)[:4]]


PARTS = {"printer": _printer, "filament": lambda app: _filament(), "projects": lambda app: _projects(),
         "deadlines": lambda app: _deadlines(), "todo": lambda app: _todo(), "parcels": lambda app: _parcels(),
         "files": lambda app: _files(), "mail": lambda app: _mail()}


def now(app, text: str, limit: int = 900) -> str:
    """The facts for this request, as a block for the prompt ('' when nothing applies)."""
    t = (text or "").lower()
    lines = [f"It's {dt.datetime.now():%a %d %b, %I:%M %p}."]
    for name, fn in PARTS.items():
        if not re.search(WANTS[name], t):
            continue
        try:
            lines += fn(app)
        except Exception as e:
            log.debug("context %s: %s", name, e)
    if len(lines) == 1:
        return ""
    block = "[What you know right now: answer from this, never guess past it]\n" + "\n".join(f"- {x}" for x in lines)
    return block[:limit]


def full(app, limit: int = 4000, talk: bool = True) -> str:
    """Everything Batsy knows right now (every section), for the thinking brain (Claude), which reads fast."""
    lines = [f"It's {dt.datetime.now():%A %d %B %Y, %I:%M %p} (India)."]
    for name, fn in PARTS.items():
        try:
            lines += _projects(full=True) if name == "projects" else fn(app)
        except Exception as e:
            log.debug("context %s: %s", name, e)
    try:  # his Mac: what's on its screen (on-device OCR), and where his time went today
        from batsy import macapi

        lines += macapi.lines(full=True)
    except Exception as e:
        log.debug("context mac: %s", e)
    try:  # what you've said lately (not when the conversation itself goes along as chat history: twice confused it)
        if not talk:
            raise StopIteration
        from batsy.memory_store import get_store

        for r in get_store().recent(6, 6 * 3600):
            if r["source"] != "alert":
                lines.append(f"Earlier ({_ago(r['t'])}) Jonathan said: {r['user'][:160]} | Batsy: {r['reply'][:160]}")
    except (Exception, StopIteration) as e:
        log.debug("context recent: %s", e)
    return "\n".join(f"- {x}" for x in lines)[:limit]
