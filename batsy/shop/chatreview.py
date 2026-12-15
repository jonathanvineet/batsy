"""The company group's whole chat, kept, and read twice a day.

Every message (who, when, the words; a picture is only noted as [photo]) is saved two ways:
  ~/.local/share/batsy/shop/wa_chat.jsonl                  the machine's copy: what the reviews read
  ~/Batsy/Brain/03 Areas/DreamForge/Group chat/<date>.md   the brain's copy, one note a day (syncs to the private brain repo)

At 9 am and 9 pm Batsy sends what's new since the last review to Claude (claude -p, the Claude Code login on this machine),
masking long numbers and email addresses first, and asks: what mattered, what was noise, the tasks and deadlines, the facts
worth keeping, and how Batsy herself should behave in this group. The answer is written to the brain
(03 Areas/DreamForge/Chat reviews/), the facts and lessons go into Batsy's memory (so she recalls them), and the tasks she
found are told to Jonathan: she doesn't start tracking them on her own.
"""
import json
import logging
import re
import threading
import time

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.shop.chatreview")
LOG = DATA_DIR / "shop" / "wa_chat.jsonl"
STATE = DATA_DIR / "shop" / "wa_chat_review.json"
HOURS = (9, 21)
_lock = threading.Lock()
MASK = re.compile(r"\b\d{9,}\b|[\w.+-]+@[\w-]+\.[\w.-]+|\b(?:upi|ifsc|pan|aadhaar|otp|cvv)\b[^\n]{0,40}", re.I)

PROMPT = """You are helping Batsy, the assistant of DreamForge (a small 3D-printing company in Chennai run by its co-founders Jonathan, Rehaan and Karan). Below is the team's WhatsApp group chat since the last review (oldest first; "Batsy" is the assistant herself).

Judge it for the team and for Batsy. Answer ONLY with JSON, no prose around it:
{"summary": "3-5 sentences on what happened",
 "necessary": ["things worth keeping: decisions, deadlines, who owns what, prices, customer facts, problems"],
 "noise": ["what was chatter that Batsy should ignore"],
 "tasks": [{"who": "name", "what": "the task", "due": "when, or empty"}],
 "facts": [{"fact": "one short third-person sentence worth remembering long term", "kind": "person|business|rule|habit|goal"}],
 "lessons": ["how Batsy should behave in this group: what she answered well, what she got wrong, what people clearly want from her (each one short sentence, imperative: 'Reply in...')"]}
Be strict: only real, durable facts; at most 8 facts and 6 lessons. If a list is empty, use []."""


def record(name: str, text: str, kind: str = "text", t: float | None = None) -> None:
    """One message of the group (or Batsy's own reply) into the log and the day's brain note."""
    text = (text or "").strip()
    if not text:
        return
    t = t or time.time()
    row = {"t": t, "who": name, "text": text[:2000], "kind": kind}
    with _lock:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    try:
        from batsy import vault

        if vault.enabled():
            day = time.strftime("%Y-%m-%d", time.localtime(t))
            line = f"{time.strftime('%H:%M', time.localtime(t))} **{name}**: {text[:2000]}".replace("\n", "  \n")
            vault.submit(_append, vault.path("areas") / "DreamForge" / "Group chat" / f"{day}.md", day, line)
    except Exception:
        log.exception("chat note")


def _append(p, day: str, line: str) -> None:
    from batsy import vault

    head = vault.frontmatter(type="group-chat", date=day, source="whatsapp group") + f"\n# DreamForge group, {day}\n\n"
    cur = vault.read(p) or head
    vault.write(p, cur.rstrip("\n") + "\n" + line + "\n")


def since(t: float) -> list[dict]:
    out = []
    try:
        for ln in LOG.read_text().splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r["t"] > t:
                out.append(r)
    except OSError:
        pass
    return out


def _state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def mask(text: str) -> str:
    return MASK.sub("[hidden]", text)


def review(app, force: bool = False) -> str:
    """Read what's new with Claude, keep what it says. Returns a one-line result."""
    from batsy import claude_code, vault
    from batsy.memory_store import get_store

    st = _state()
    last = float(st.get("last") or 0)
    rows = since(last)
    if len(rows) < 3 and not force:
        return "nothing new to review"
    chat = "\n".join(f"{time.strftime('%d %b %H:%M', time.localtime(r['t']))} {r['who']}: {mask(r['text'])}" for r in rows)[-24000:]
    said = claude_code.run(PROMPT + "\n\nChat:\n" + chat + "\n\nDo not use any tools. Answer with the JSON only.",
                           "reviewing the team chat", timeout=300, cfg=app.cfg)
    m = re.search(r"\{.*\}", said or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else None
    except ValueError:
        data = None
    if not data:
        log.warning("chat review: no usable answer: %s", (said or "")[:200])
        return "Claude's answer couldn't be read; I'll try again at the next review"
    now = time.time()
    store = get_store()
    from batsy import memory_learn

    kept = 0
    with store.lock, store.db:
        memory_learn._meta(store)
    items = [(f.get("fact"), f.get("kind") or "business") for f in (data.get("facts") or []) if isinstance(f, dict)]
    items += [(f"In the DreamForge group, {l[0].lower() + l[1:]}" if not l.lower().startswith("in the") else l, "rule")
              for l in (data.get("lessons") or []) if isinstance(l, str) and l.strip()]
    for fact, kind in items:
        fact = str(fact or "").strip()[:240]
        if len(fact.split()) < 4 or memory_learn._dup(store, fact):
            continue
        fid = store.add_fact(fact)
        with store.lock, store.db:
            store.db.execute("INSERT OR REPLACE INTO fact_meta (id, kind, sure, src, t) VALUES (?,?,?,?,?)",
                             (fid, str(kind)[:16], 0.8, "group chat review", now))
        kept += 1

    def lst(k):
        return "\n".join(f"- {x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)}" for x in (data.get(k) or [])) or "- none"

    tasks = [t for t in (data.get("tasks") or []) if isinstance(t, dict) and t.get("what")]
    tl = "\n".join(f"- **{t.get('who') or '?'}**: {t['what']}" + (f" (by {t['due']})" if t.get("due") else "") for t in tasks) or "- none"
    stamp = time.strftime("%Y-%m-%d %H%M", time.localtime(now))
    note = (vault.frontmatter(type="chat-review", date=time.strftime("%Y-%m-%d", time.localtime(now)), messages=len(rows)) +
            f"\n# Group chat review {stamp}\n\n{data.get('summary') or ''}\n\n## Necessary\n{lst('necessary')}\n\n"
            f"## Noise\n{lst('noise')}\n\n## Tasks I found\n{tl}\n\n## What Batsy should learn\n{lst('lessons')}\n")
    vault.submit(vault.write, vault.path("areas") / "DreamForge" / "Chat reviews" / f"{stamp}.md", note)
    STATE.write_text(json.dumps({"last": rows[-1]["t"] if rows else now, "at": now, "learned": kept}))
    if tasks:
        try:
            app.announce("Chat review: " + "; ".join(f"{t.get('who') or '?'}: {t['what']}" for t in tasks[:4]) +
                         ". I'm not tracking these yet. Say 'track them' in the group if you want me to.", kind="chatreview")
        except Exception:
            log.exception("chat review announce")
    log.info("chat review: %d messages, %d things learned, %d tasks", len(rows), kept, len(tasks))
    return f"read {len(rows)} messages; learned {kept} things; {len(tasks)} tasks found"


def start(app) -> None:
    done = {"slot": ""}

    def loop():
        time.sleep(120)
        try:
            if not STATE.exists() and len(since(0)) >= 3:  # the very first one: what was saved so far, read once now
                log.info("chat review (first): %s", review(app))
        except Exception:
            log.exception("chat review first")
        while True:
            time.sleep(60)
            try:
                lt = time.localtime()
                slot = f"{time.strftime('%Y-%m-%d', lt)} {lt.tm_hour}"
                if lt.tm_hour in HOURS and done["slot"] != slot:
                    done["slot"] = slot
                    log.info("chat review: %s", review(app))
            except Exception:
                log.exception("chat review")

    threading.Thread(target=loop, daemon=True, name="chat-review").start()
    log.info("chat review: twice a day (9 am, 9 pm)")
