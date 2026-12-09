"""Telling Batsy you did something ticks it off: "I got the documents from college" closes "go to college and get my
documents" (it used to say "one less thing" and leave it open, then remind him to go the next time).

  said_done(app, n)     "I got / did / finished / picked up / submitted / bought ... X": the to-do that matches
  ask_after(app, place) back from "I'm leaving for college": the to-do it was for, so the welcome back can ask
  answer(app, n)        "yes" / "yeah, got it" to that question: ticked

A to-do with several parts ("...documents and then the power bank from Kalyana") keeps the parts not done yet.
"""
import datetime as dt
import re
import time

DONE = re.compile(r"^(?:yeah |yes |ok |okay |so |and )?(?:i |we )(?:just |already |finally )?(?:got|did|finished|completed|"
                  r"picked up|collected|submitted|sent|bought|delivered|paid|returned|fixed|printed|went to)"
                  r"(?: (?:done|got|finished))?\b(.+)$")
YES = re.compile(r"^(?:yes|yeah|yep|yup|done|i did|got it|did it|sure did|all done|it'?s done)\b")
STOP = {"the", "a", "an", "my", "from", "to", "for", "and", "then", "i", "have", "get", "go", "at", "of", "it", "some",
        "this", "that", "with", "on", "in", "up", "done", "today", "already", "just"}
PARTS = re.compile(r",? (?:and then|and also|then|after that) (?:i (?:have|need) to |i'?ll |to )?", re.I)


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z]+", text.lower()) if w not in STOP and len(w) > 2}


def _open(days_back: int = 2, days_ahead: int = 3) -> list[dict]:
    from batsy.memory_store import get_store

    d = dt.date.today()
    return [dict(r) for r in get_store().agenda_range((d - dt.timedelta(days=days_back)).isoformat(),
                                                      (d + dt.timedelta(days=days_ahead)).isoformat()) if not r["done"]]


def _best(words: set[str]) -> tuple[dict, str] | None:
    """The open to-do (and the part of it) that shares the most words with what he said."""
    best, score = None, 0
    for item in _open():
        for part in PARTS.split(item["text"]):
            s = len(words & _words(part))
            if s > score:
                best, score = (item, part.strip(" ,.")), s
    return best if score >= 1 else None


def _tick(item: dict, part: str) -> str:
    from batsy.memory_store import get_store

    st = get_store()
    st.tick_agenda(item["id"])
    rest = [p.strip(" ,.") for p in PARTS.split(item["text"]) if p.strip(" ,.") and p.strip(" ,.") != part]
    if rest:  # the parts not done yet stay on the list
        st.add_agenda(item["day"], " and then ".join(rest))
        return f"Ticked off: {part}. Still on the list: {' and then '.join(rest)}."
    return f"Ticked off: {part}."


def said_done(app, n: str) -> str | None:
    m = DONE.match(n)
    if not m:
        return None
    hit = _best(_words(m.group(1)))
    if not hit:
        return None
    app.pending_done = None
    return _tick(*hit)


def ask_after(app, place: str) -> str | None:
    """He's back from `place`: the to-do he went for (the welcome back asks about it; "yes" ticks it)."""
    hit = _best(_words(place))
    if not hit:
        return None
    app.pending_done = {"item": hit[0], "part": hit[1], "t": time.time()}
    return hit[1]


def answer(app, n: str) -> str | None:
    p = getattr(app, "pending_done", None)
    if not p or time.time() - p["t"] > 900 or not YES.match(n):
        return None
    app.pending_done = None
    return _tick(p["item"], p["part"])
