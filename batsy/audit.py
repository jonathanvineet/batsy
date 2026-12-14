"""What Batsy did, and what went wrong: one place to look.

Two jobs:
  AUDIT      every tool that acts (or fails) is written down: when, what you said, which tool, with what, what it answered, ok or not.
             Read it in the app (More > What Batsy did) or ask Batsy. Nothing is ever done silently.
  FLYWHEEL   what went wrong becomes a test: a failed tool, a request Batsy couldn't place, or you correcting it ("no, I said...")
             is saved to tests/brain_candidates.json with what you said. Fill in what a good answer is (`expect`), move it into
             brain_cases.json, and `tests/brain_eval.py` checks it forever after. The more it fails, the better it gets.

Action tiers (what needs you):  DO = read-only or reversible, just do it.  ASK = changes the world or can't be undone
(printing, sending, deleting, calling, paying): it asks "yes?" first. NEVER = the printer's safety (Batsy never overrides a
heater cutoff) and your secrets.
"""
import json
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.audit")
DB = DATA_DIR / "audit.db"
CANDIDATES = Path(__file__).resolve().parents[1] / "tests" / "brain_candidates.json"
_lock = threading.Lock()
CORRECTION = re.compile(r"^(?:no[,.! ]|nope|not that|that'?s (?:not|wrong)|wrong|i (?:said|meant|asked)|i didn'?t (?:say|ask|mean)|"
                        r"why did you|don'?t do that|stop that|undo)", re.I)
TIERS = {"ASK": re.compile(r"print|send|mail|call|deliver|delete|remove|pay|group|confirm|cancel|reply|post|push", re.I)}


def _con() -> sqlite3.Connection:
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, t REAL, said TEXT, tool TEXT, args TEXT, receipt TEXT, "
              "ok INTEGER, acts INTEGER)")
    return c


def tier(tool: str) -> str:
    return "ASK" if TIERS["ASK"].search(tool) else "DO"


def record(said: str, tool: str, args, receipt: str, ok: bool, acts: bool) -> None:
    """A tool ran. Acting tools and every failure are kept; harmless successful reads are not (they would drown the rest)."""
    if ok and not acts:
        return
    try:
        with _lock, _con() as c:
            c.execute("INSERT INTO audit (t, said, tool, args, receipt, ok, acts) VALUES (?,?,?,?,?,?,?)",
                      (time.time(), said[:300], tool, json.dumps(args, default=str)[:400], (receipt or "")[:300], int(bool(ok)), int(bool(acts))))
    except Exception:
        log.exception("audit")
    if not ok:
        candidate(said, f"tool {tool} failed: {(receipt or '')[:80]}")


def recent(n: int = 40, only_failed: bool = False) -> list[dict]:
    with _lock, _con() as c:
        rows = c.execute(f"SELECT * FROM audit {'WHERE ok = 0' if only_failed else ''} ORDER BY id DESC LIMIT ?", (n,)).fetchall()
    return [{**dict(r), "tier": tier(r["tool"])} for r in rows]


def summary(days: float = 1.0) -> dict:
    since = time.time() - days * 86400
    with _lock, _con() as c:
        a = c.execute("SELECT count(*) n, sum(ok) good FROM audit WHERE t > ?", (since,)).fetchone()
    return {"actions": a["n"] or 0, "failed": (a["n"] or 0) - (a["good"] or 0)}


def candidate(said: str, why: str) -> None:
    """Save what went wrong as a future test (de-duplicated by what you said)."""
    said = (said or "").strip()
    if len(said.split()) < 2:
        return
    try:
        cur = json.loads(CANDIDATES.read_text()) if CANDIDATES.exists() else []
        if any(c.get("say", "").lower() == said.lower() for c in cur):
            return
        cur.append({"id": f"auto-{int(time.time())}", "say": said, "why": why, "when": time.strftime("%Y-%m-%d %H:%M"),
                    "expect": {}})
        CANDIDATES.write_text(json.dumps(cur[-300:], indent=1))
    except (OSError, ValueError):
        log.exception("candidate")


def corrected(previous_said: str, now_said: str) -> bool:
    """You're correcting Batsy: the request before this one went wrong. True if it was recorded."""
    if CORRECTION.match(now_said.strip()) and previous_said:
        candidate(previous_said, f"you corrected it: {now_said[:80]!r}")
        return True
    return False


def candidates_count() -> int:
    try:
        return len(json.loads(CANDIDATES.read_text()))
    except (OSError, ValueError):
        return 0


_prev = {"said": ""}


def note_request(text: str) -> None:
    """Every request passes here: if it corrects the one before, that one is saved as a test."""
    try:
        corrected(_prev["said"], text)
    except Exception:
        log.exception("note_request")
    if not CORRECTION.match(text.strip()):
        _prev["said"] = text
