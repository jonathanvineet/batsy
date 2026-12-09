"""What Batsy said (or would have) while nobody was there to hear it, kept for when he's back.

Rehaan's call ended at 17:01 and Batsy read the summary to an empty room; he came back at 18:28 and 18:57 and was never told
what Rehaan said. Anything announced with a `kind` (a call, mail, a print finishing, a caller's question) while he isn't
in front of the camera is kept here; the welcome back reads it out and marks it heard, and the world block lists it
("what did I miss?"). Small talk and status noise (kind "") is never queued.
"""
import json
import logging
import time

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.missed")
FILE = DATA_DIR / "missed.json"
KINDS = {"call": 0, "caller": 0, "reminder": 0, "mail": 1, "print": 1, "alert": 1, "nudge": 2, "order": 1}  # (the order they're read in)
KEEP = 24 * 3600


def _all() -> list[dict]:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return []


def add(kind: str, text: str) -> None:
    items = [x for x in _all() if time.time() - x["t"] < KEEP and x["text"] != text]
    items.append({"t": time.time(), "kind": kind, "text": text, "heard": False})
    FILE.write_text(json.dumps(items[-40:]))
    log.info("kept for when he's back (%s): %s", kind, text[:80])


def pending() -> list[dict]:
    """Not yet heard, calls first, then the rest oldest first."""
    items = [x for x in _all() if not x["heard"] and time.time() - x["t"] < KEEP]
    return sorted(items, key=lambda x: (KINDS.get(x["kind"], 3), x["t"]))


def mark_heard(items: list[dict] | None = None) -> None:
    ts = {x["t"] for x in (items if items is not None else pending())}
    FILE.write_text(json.dumps([{**x, "heard": x["heard"] or x["t"] in ts} for x in _all()]))
