"""Batsy learns you: durable facts from what you say, kept with where they came from, shown to you, correctable.

The `facts` table was empty: Batsy only "remembered" by searching old conversations. Now, every few real exchanges, a small
model reads them and writes down what is worth keeping (who someone is, how you like things, a rule, a price, a habit), not
a one-off command or the print's current progress. Each fact keeps its kind, how sure it was, and the exchange it came from,
and shows in the app (More > What Batsy knows) with a button to delete it. Said wrong? "That's wrong" saves the request as a
test too (audit.py). Facts feed straight into the existing recall (persona.recall / memory_store.build_context).

It uses Groq (a few small requests a day), never the HP while the printer is printing: a long local model run there competes
with the print's streaming.
"""
import json
import logging
import re
import threading
import time

log = logging.getLogger("batsy.memory_learn")
EVERY = 4            # exchanges that make a batch
MAX_WAIT = 20 * 60   # s: a smaller batch is read anyway after this
SOURCES = {"voice", "typed", "phone", "mac", "web"}
PROMPT = """You keep a notebook about Jonathan, who runs a small 3D-printing business (PrintDesk) in India. From the conversation below, list the DURABLE facts worth remembering: people (who they are, how they relate to him, phone), preferences (how he likes things done), rules (always / never), business facts (prices, customers, suppliers, agreements), equipment, habits, goals.
NOT: one-off commands, what is printing right now, the time, small talk, anything Batsy said that he didn't confirm.
Each fact: one short sentence, third person, starting with the subject ("Mithilesh is a customer who ordered the Face Shell and horns").
Answer only JSON: {"facts":[{"fact":"...","kind":"person|preference|rule|business|equipment|habit|goal","sure":0.0-1.0}]}. If nothing, {"facts":[]}."""
_buf: list[dict] = []
_lock = threading.Lock()
_started = False


def _meta(store):
    store.db.execute("CREATE TABLE IF NOT EXISTS fact_meta (id TEXT PRIMARY KEY, kind TEXT, sure REAL, src TEXT, t REAL, confirmed INTEGER DEFAULT 0)")


def observe(source: str, user: str, reply: str) -> None:
    """Called for every exchange (memory_store.add_exchange)."""
    if source not in SOURCES or len((user or "").split()) < 3:
        return
    with _lock:
        _buf.append({"t": time.time(), "user": user[:400], "reply": (reply or "")[:300]})
        del _buf[:-40]


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if len(w) > 2}


def _dup(store, fact: str) -> bool:
    a = _words(fact)
    for r in store.all_facts():
        b = _words(r["fact"])
        if a and b and len(a & b) / len(a | b) > 0.6:
            return True
    return False


def extract(text: str) -> list[dict]:
    from batsy import groq

    if not groq.ready():
        return []
    reply, _ = groq.chat([{"role": "system", "content": PROMPT}, {"role": "user", "content": text}], max_tokens=500,
                         prefer="openai/gpt-oss-20b")
    m = re.search(r"\{.*\}", reply, re.S)
    if not m:
        return []
    try:
        return [f for f in json.loads(m.group(0)).get("facts", []) if isinstance(f, dict) and f.get("fact")]
    except ValueError:
        return []


def learn_now(store) -> int:
    """Read the buffered exchanges; returns how many new facts were kept."""
    with _lock:
        batch = list(_buf)
        _buf.clear()
    if not batch:
        return 0
    text = "\n".join(f"Jonathan: {b['user']}\nBatsy: {b['reply']}" for b in batch)
    try:
        found = extract(text)
    except Exception as e:
        log.info("learning from the conversation failed (%s): trying again later", e)
        with _lock:
            _buf[:0] = batch
        return 0
    kept = 0
    with store.lock, store.db:
        _meta(store)
    for f in found:
        fact, sure = str(f["fact"]).strip()[:240], float(f.get("sure") or 0)
        if sure < 0.7 or len(fact.split()) < 4 or _dup(store, fact):
            continue
        fid = store.add_fact(fact)
        with store.lock, store.db:
            store.db.execute("INSERT OR REPLACE INTO fact_meta (id, kind, sure, src, t) VALUES (?,?,?,?,?)",
                             (fid, str(f.get("kind") or "")[:16], sure, batch[0]["user"][:80], time.time()))
        kept += 1
    if kept:
        log.info("memory: learned %d new fact%s", kept, "" if kept == 1 else "s")
    return kept


def facts(store) -> list[dict]:
    with store.lock, store.db:
        _meta(store)
        rows = store.db.execute("SELECT f.id, f.t, f.fact, m.kind, m.sure, m.src, m.confirmed FROM facts f LEFT JOIN fact_meta m ON m.id = f.id "
                                "ORDER BY f.t DESC").fetchall()
    return [{"id": r["id"], "t": r["t"], "fact": r["fact"], "kind": r["kind"] or "told", "sure": r["sure"], "from": r["src"],
             "confirmed": bool(r["confirmed"])} for r in rows]


def confirm(store, fid: str) -> bool:
    with store.lock, store.db:
        _meta(store)
        return store.db.execute("UPDATE fact_meta SET confirmed = 1 WHERE id = ?", (fid,)).rowcount > 0


def start(app) -> None:
    global _started
    if _started:
        return
    _started = True

    def loop():
        from batsy.memory_store import get_store

        while True:
            time.sleep(60)
            try:
                with _lock:
                    n, old = len(_buf), (time.time() - _buf[0]["t"]) if _buf else 0
                if n >= EVERY or (n and old > MAX_WAIT):
                    learn_now(get_store())
            except Exception:
                log.exception("memory loop")

    threading.Thread(target=loop, daemon=True, name="memory-learn").start()
