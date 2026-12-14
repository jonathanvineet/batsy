"""Local memory: every exchange and remembered fact lives in SQLite on this laptop.

Instead of sending the whole conversation to Claude each time, Batsy sends only a short recent
transcript plus the few memories a local full-text search (FTS5) finds relevant. That keeps each
request small no matter how long Batsy has been running.
"""
import json
import re
import sqlite3
import threading
import time
import uuid

from batsy.config import DATA_DIR

DB_PATH = DATA_DIR / "memory.db"
LEGACY_FACTS = DATA_DIR / "memory.json"

_STOP = set("""a an and are as at be but by can could did do does for from get got have he her him his how i if
in into is it its just let like me my no not now of on or our please she so that the their them then there
these they this to too up us was we were what when where which who why will with would you your yes ok okay
hey batsy tell show make want need know think going something thing""".split())


def _terms(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return list(dict.fromkeys(w for w in words if len(w) > 2 and w not in _STOP))[:12]


def _clip(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


class MemoryStore:
    def __init__(self, path=DB_PATH):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.fts = True
        with self.lock, self.db:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS exchanges (id INTEGER PRIMARY KEY, t REAL, source TEXT,
                    user TEXT, reply TEXT, actions TEXT);
                CREATE TABLE IF NOT EXISTS facts (id TEXT PRIMARY KEY, t REAL, fact TEXT);
                CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS documents (path TEXT PRIMARY KEY, name TEXT, summary TEXT, t REAL);
                CREATE TABLE IF NOT EXISTS doc_chunks (id INTEGER PRIMARY KEY, path TEXT, page INTEGER, text TEXT);
                CREATE TABLE IF NOT EXISTS agenda (id INTEGER PRIMARY KEY, day TEXT, text TEXT, t REAL);
                CREATE INDEX IF NOT EXISTS agenda_day ON agenda(day);
            """)
            if "done" not in [r[1] for r in self.db.execute("PRAGMA table_info(agenda)")]:
                self.db.execute("ALTER TABLE agenda ADD COLUMN done REAL")  # when it was ticked off (None: not yet)
            try:
                self.db.executescript("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS exchanges_fts USING fts5(user, reply, actions,
                        content='exchanges', content_rowid='id');
                    CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(fact, content='facts', content_rowid='rowid');
                    CREATE TRIGGER IF NOT EXISTS ex_ai AFTER INSERT ON exchanges BEGIN
                        INSERT INTO exchanges_fts(rowid, user, reply, actions) VALUES (new.id, new.user, new.reply, new.actions);
                    END;
                    CREATE VIRTUAL TABLE IF NOT EXISTS doc_fts USING fts5(text, content='doc_chunks', content_rowid='id');
                    CREATE TRIGGER IF NOT EXISTS doc_ai AFTER INSERT ON doc_chunks BEGIN
                        INSERT INTO doc_fts(rowid, text) VALUES (new.id, new.text);
                    END;
                    CREATE TRIGGER IF NOT EXISTS doc_ad AFTER DELETE ON doc_chunks BEGIN
                        INSERT INTO doc_fts(doc_fts, rowid, text) VALUES ('delete', old.id, old.text);
                    END;
                    CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
                        INSERT INTO facts_fts(rowid, fact) VALUES (new.rowid, new.fact);
                    END;
                    CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
                        INSERT INTO facts_fts(facts_fts, rowid, fact) VALUES ('delete', old.rowid, old.fact);
                    END;
                """)
            except sqlite3.OperationalError:
                self.fts = False  # sqlite built without FTS5: fall back to LIKE searches
        self._import_legacy()

    def _import_legacy(self) -> None:
        if not LEGACY_FACTS.exists():
            return
        try:
            for f in json.loads(LEGACY_FACTS.read_text()):
                self.add_fact(f["fact"], fid=f.get("id"))
            LEGACY_FACTS.rename(LEGACY_FACTS.with_suffix(".json.imported"))
        except (ValueError, KeyError, OSError):
            pass

    # --- conversation -----------------------------------------------------
    def add_exchange(self, source: str, user: str, reply: str, actions: list[str]) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT INTO exchanges (t, source, user, reply, actions) VALUES (?,?,?,?,?)",
                            (time.time(), source, user, reply, "; ".join(actions)))
        try:  # what's worth keeping about him is written down in the background (memory_learn.py)
            from batsy import memory_learn

            memory_learn.observe(source, user, reply)
        except Exception:
            pass

    def session_start(self) -> float:
        row = self.db.execute("SELECT value FROM state WHERE key='session_start'").fetchone()
        return float(row["value"]) if row else 0.0

    def new_session(self) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO state VALUES ('session_start', ?)", (str(time.time()),))

    def recent(self, limit: int, max_age_s: float) -> list[sqlite3.Row]:
        since = max(self.session_start(), time.time() - max_age_s)
        with self.lock:
            rows = self.db.execute("SELECT * FROM exchanges WHERE t >= ? ORDER BY id DESC LIMIT ?",
                                   (since, limit)).fetchall()
        return rows[::-1]

    def search_exchanges(self, text: str, limit: int, before_id: int | None) -> list[sqlite3.Row]:
        terms = _terms(text)
        if not terms:
            return []
        cap = before_id if before_id is not None else 1 << 62
        with self.lock:
            if self.fts:
                q = " OR ".join(f'"{t}"' for t in terms)
                return self.db.execute(
                    "SELECT e.* FROM exchanges_fts f JOIN exchanges e ON e.id = f.rowid "
                    "WHERE exchanges_fts MATCH ? AND e.id < ? ORDER BY bm25(exchanges_fts) LIMIT ?",
                    (q, cap, limit)).fetchall()
            like = " OR ".join("(user LIKE ? OR reply LIKE ?)" for _ in terms)
            args = [a for t in terms for a in (f"%{t}%", f"%{t}%")]
            return self.db.execute(f"SELECT * FROM exchanges WHERE ({like}) AND id < ? ORDER BY id DESC LIMIT ?",
                                   (*args, cap, limit)).fetchall()

    # --- facts ------------------------------------------------------------
    def add_fact(self, fact: str, fid: str | None = None) -> str:
        fid = fid or uuid.uuid4().hex[:5]
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO facts (id, t, fact) VALUES (?,?,?)", (fid, time.time(), fact))
        _changed()
        return fid

    def forget_fact(self, fid: str) -> bool:
        with self.lock, self.db:
            gone = self.db.execute("DELETE FROM facts WHERE id = ?", (fid,)).rowcount > 0
        _changed()
        return gone

    def all_facts(self) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute("SELECT * FROM facts ORDER BY t").fetchall()

    def search_facts(self, text: str, limit: int) -> list[sqlite3.Row]:
        terms = _terms(text)
        if not terms:
            return []
        with self.lock:
            if self.fts:
                q = " OR ".join(f'"{t}"' for t in terms)
                return self.db.execute(
                    "SELECT facts.* FROM facts_fts JOIN facts ON facts.rowid = facts_fts.rowid "
                    "WHERE facts_fts MATCH ? ORDER BY bm25(facts_fts) LIMIT ?", (q, limit)).fetchall()
            like = " OR ".join("fact LIKE ?" for _ in terms)
            return self.db.execute(f"SELECT * FROM facts WHERE {like} LIMIT ?",
                                   (*[f"%{t}%" for t in terms], limit)).fetchall()

    # --- documents Batsy has read ("learn from this pdf") -------------------------------------------
    def add_document(self, path: str, name: str, pages: list[tuple[int, str]]) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM doc_chunks WHERE path = ?", (path,))
            self.db.execute("INSERT INTO documents (path, name, t) VALUES (?,?,?) ON CONFLICT(path) DO UPDATE "
                            "SET t = excluded.t", (path, name, time.time()))
            for page, text in pages:
                words = text.split()
                for i in range(0, len(words), 180):  # ~1 paragraph per chunk
                    self.db.execute("INSERT INTO doc_chunks (path, page, text) VALUES (?,?,?)",
                                    (path, page, " ".join(words[i:i + 200])))

    def set_document_summary(self, path: str, summary: str) -> None:
        with self.lock, self.db:
            self.db.execute("UPDATE documents SET summary = ? WHERE path = ?", (summary, path))

    def search_documents(self, text: str, limit: int = 2) -> list[sqlite3.Row]:
        terms = _terms(text)
        if not terms or not self.fts:
            return []
        with self.lock:
            return self.db.execute(
                "SELECT c.*, d.name FROM doc_fts f JOIN doc_chunks c ON c.id = f.rowid JOIN documents d ON d.path = c.path "
                "WHERE doc_fts MATCH ? ORDER BY bm25(doc_fts) LIMIT ?",
                (" OR ".join(f'"{t}"' for t in terms), limit)).fetchall()

    # --- agenda (plans per day, filled by the good-night routine or the agenda tool) --------------
    def add_agenda(self, day: str, text: str) -> int:
        text = todo_text(text)
        with self.lock, self.db:
            rid = self.db.execute("INSERT INTO agenda (day, text, t) VALUES (?,?,?)", (day, text, time.time())).lastrowid
        try:  # the day's note in the brain: a checkbox under Plan
            import datetime as dt

            from batsy import vault, vault_capture

            if vault._q is not None:
                vault_capture.plan(dt.date.fromisoformat(day), text)
        except Exception:
            pass
        return rid

    def agenda_for(self, day: str) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute("SELECT * FROM agenda WHERE day = ? ORDER BY id", (day,)).fetchall()

    def agenda_range(self, start: str, end: str) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute("SELECT * FROM agenda WHERE day BETWEEN ? AND ? ORDER BY day, id",
                                   (start, end)).fetchall()

    def tick_agenda(self, item_id: int, done: bool = True) -> bool:
        """Ticked off ("finished making the video"): stays on the day, crossed out."""
        with self.lock, self.db:
            return self.db.execute("UPDATE agenda SET done = ? WHERE id = ?",
                                   (time.time() if done else None, item_id)).rowcount > 0

    def remove_agenda(self, item_id: int) -> bool:
        with self.lock, self.db:
            return self.db.execute("DELETE FROM agenda WHERE id = ?", (item_id,)).rowcount > 0

    # --- the context block sent with each request -------------------------
    def build_context(self, text: str, cfg, recent: int | None = None, related: int | None = None,
                      all_facts: bool = True) -> str:
        m = dict(cfg.get("memory"))
        if recent is not None:
            m["recent_exchanges"] = recent
        if related is not None:
            m["related_exchanges"] = related
        parts = []

        facts = self.all_facts()
        if len(facts) > m["all_facts_below"] or not all_facts:
            facts = self.search_facts(text, m["max_facts"] if all_facts else 4)
        if facts:
            parts.append("[Things you remember]\n" + "\n".join(f"- ({f['id']}) {f['fact']}" for f in facts))

        docs = self.search_documents(text, 1) if len(_terms(text)) >= 2 else []
        if docs:
            parts.append("[From documents you've read]\n" + "\n".join(
                f"{d['name']} p.{d['page']}: {_clip(d['text'], 400)}" for d in docs))

        try:  # Jonathan's notes (the Obsidian brain), when they really match
            from batsy import vault, vault_index

            notes = vault_index.context_block(text) if vault._q is not None else ""
        except Exception:
            notes = ""
        if notes:
            parts.append(notes)

        recent = self.recent(m["recent_exchanges"], m["recent_minutes"] * 60)
        oldest = recent[0]["id"] if recent else None
        older = self.search_exchanges(text, m["related_exchanges"], oldest)
        if older:
            older = [r for r in older if r["source"] != "alert"]
        if older:
            parts.append("[Possibly related older conversation]\n" + "\n".join(
                f"{time.strftime('%b %d', time.localtime(r['t']))} user: {_clip(r['user'], 160)} | "
                f"you: {_clip(r['reply'], 200)}" for r in older))
        if recent:
            lines = []
            for r in recent:
                stamp = time.strftime("%H:%M", time.localtime(r["t"]))
                if r["source"] == "alert":
                    lines.append(f"{stamp} you announced: {_clip(r['reply'], 200)}")
                    continue
                lines.append(f"{stamp} user: {_clip(r['user'], 300)}")
                did = f" [did: {_clip(r['actions'], 300)}]" if r["actions"] else ""
                lines.append(f"{stamp} you: {_clip(r['reply'], 400)}{did}")
            parts.append("[Recent conversation, oldest first]\n" + "\n".join(lines))
        return "\n\n".join(parts)


_store: MemoryStore | None = None


def _changed() -> None:
    """Facts changed: the brain's About Jonathan note follows (on the brain's writer thread)."""
    try:
        from batsy import vault, vault_capture

        if vault._q is not None:
            vault_capture.fact_changed()
    except Exception:
        pass


def get_store() -> MemoryStore:
    global _store
    if _store is None:
        _store = MemoryStore()
    return _store


def todo_text(raw: str) -> str:
    """A to-do as a short task, not the sentence it was said in:
    "No, I don't think so. But I have to deliver the Noel John Sprint." -> "Deliver Noel John's print".
    (Every to-do comes through add_agenda, whichever handler made it.)"""
    import re

    t = re.sub(r"\s+", " ", raw or "").strip()
    suffix = ""
    m = re.search(r"\s*(\([^)]*\))\s*$", t)  # "(Scaler hackathon)", "(email from …)": kept as they are
    if m:
        t, suffix = t[:m.start()], " " + m.group(1)
    sentences = [x for x in re.split(r"(?<=[.!?])\s+", t) if x]
    t = next((x for x in sentences if re.search(r"\b(?:have|has|need|needs|got|gotta|must|should|remember)\b", x, re.I)),
             sentences[-1] if sentences else t)
    t = re.sub(r"^(?:(?:no|yes|yeah|okay|ok|so|and|but|well|also|actually|um|uh)[, ]+)+", "", t, flags=re.I)
    t = re.sub(r"^(?:i|we)(?:'ve| have| had| need| needed| must| should| got| gotta| am going| was going)?(?: got)? "
               r"(?:to|gotta) ", "", t, flags=re.I)
    t = re.sub(r"^remember to ", "", t, flags=re.I)
    t = re.sub(r"\b(?:the )?((?:[A-Z][a-z]+ ?){1,3}) Sprint\b", lambda m: m.group(1).strip() + "'s print", t)  # heard
    t = re.sub(r"\b(?:today|tonight|tomorrow)\b", "", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" ,.;:")
    return ((t[:1].upper() + t[1:]) if t else (raw or "").strip()) + suffix
