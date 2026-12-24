"""Batsy on the web, over Tailscale only: http://<this laptop>:8765/web

Nobody signs in. Tailscale tells Batsy who each visitor is (`tailscale whois`), and that decides what they get:
- You (the laptop's own Tailscale login, or the paired phone app): everything, plus the Remote panel (Batsy's
  service, live log, doctor, restart/update, Claude Remote Control, and yes/no questions for risky actions when
  you're not at the laptop).
- Friends: the people in [files] senders (Tailscale login -> name; the same list that may send you files). Each
  gets their own space: a chat with Batsy, their own research with a map of it, their own reminders (sent to
  their browser), the files they've sent you, and the printer's status. Their chats and research run in Claude
  with web search only: no shell, no files, nothing on your machines, none of your memories or conversations (and
  none of the laptop's own Claude settings or CLAUDE.md: see _claude).
  Each friend also has their own brain (web/<person>/brain.json): what Batsy should know about them and how it
  should answer them. They edit it (the Brain panel, the Windows app's settings, or "remember ..." / "forget ...")
  and Batsy adds to it as they chat. It's theirs only: nothing of yours goes in, and it's never shown to anyone else.
  The Windows app works for friends too: on someone else's Tailscale login it runs in friend mode, on these routes
  (/api/web/ask with a picture, /api/web/voice), instead of the Mac API that drives your own computers.
- Anyone else on the tailnet: a page saying to ask you to be added.

Data: web.db (chats, reminders, research) and web/<person>/ in Batsy's data folder.
"""
import datetime as dt
import ipaddress
import json
import logging
import re
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from batsy.config import DATA_DIR, SOURCE_DIR

log = logging.getLogger("batsy.web")
UI = SOURCE_DIR / "web_ui"        # the website: the original design again (14 Dec 2026: he liked it better)
OLD_UI = SOURCE_DIR / "app_ui"    # the app's newer design, at /web-old/
DB = DATA_DIR / "web.db"
TAILNET = [ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48")]
_lock = threading.Lock()


# --- who's this -------------------------------------------------------------------------------------------------------
class Person:
    def __init__(self, login: str, name: str, owner: bool):
        self.login, self.name, self.owner = login, name, owner
        self.key = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "someone"

    def public(self) -> dict:
        return {"name": self.name, "owner": self.owner, "login": self.login}


_who: dict[str, tuple[float, Person | None]] = {}


def person(app, ip: str, has_token: bool, serve_login: str = "") -> Person | None:
    """The visitor: by the phone app's token (you), else by their Tailscale identity: their tailnet address, or,
    through `tailscale serve` (https://<laptop>.<tailnet>.ts.net, which reaches Batsy from 127.0.0.1), the
    Tailscale-User-Login header tailscaled adds. None = not allowed."""
    owner_name = app.cfg.get("user.name") or "Jonathan"
    if has_token:
        return Person("", owner_name, True)
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if addr.is_loopback and serve_login:
        return _by_login(app, serve_login.lower())
    if not any(addr in net for net in TAILNET):
        return None  # only over Tailscale: never the LAN or anything else
    hit = _who.get(ip)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    from batsy import inbox

    w = inbox.whois(ip)
    p = _by_login(app, w[0]) if w else None
    _who[ip] = (time.time(), p)
    return p


def _by_login(app, login: str) -> Person | None:
    from batsy import inbox

    owner_name = app.cfg.get("user.name") or "Jonathan"
    friends = {k.lower(): v for k, v in (app.cfg.get("files.senders") or {}).items()}
    if login == inbox.my_login():
        return Person(login, owner_name, True)
    if login in friends:
        return Person(login, friends[login], False)
    return None


def stranger_login(ip: str) -> str:
    from batsy import inbox

    w = inbox.whois(ip)
    return w[0] if w else ""


# --- storage ----------------------------------------------------------------------------------------------------------
def _db() -> sqlite3.Connection:
    c = sqlite3.connect(str(DB), timeout=10)
    c.row_factory = sqlite3.Row
    c.executescript("""
        CREATE TABLE IF NOT EXISTS chats (id INTEGER PRIMARY KEY, who TEXT, t REAL, role TEXT, text TEXT);
        CREATE INDEX IF NOT EXISTS chats_who ON chats(who, id);
        CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY, who TEXT, due REAL, text TEXT,
            fired INTEGER DEFAULT 0, created REAL);
        CREATE TABLE IF NOT EXISTS research (id INTEGER PRIMARY KEY, who TEXT, t REAL, topic TEXT, status TEXT,
            note TEXT, data TEXT, done REAL);
    """)
    for col in ("parent INTEGER", "ask TEXT"):   # follow-ups: a revision remembers what it revises and what was asked
        try:
            c.execute("ALTER TABLE research ADD COLUMN " + col)
        except sqlite3.OperationalError:
            pass
    return c


def _q(sql: str, args=(), one=False):
    with _lock, _db() as c:
        cur = c.execute(sql, args)
        rows = [dict(r) for r in cur.fetchall()]
        return (rows[0] if rows else None) if one else rows


def _exec(sql: str, args=()) -> int:
    with _lock, _db() as c:
        return c.execute(sql, args).lastrowid


def _say(who: str, role: str, text: str) -> None:
    _exec("INSERT INTO chats (who, t, role, text) VALUES (?,?,?,?)", (who, time.time(), role, text))


# --- the friends' sandbox: Claude with web search, and nothing else --------------------------------------------------
FRIEND_BRIEF = """You are Batsy, {name}'s assistant. (Batsy is {owner}'s; {name} is {owner}'s friend and uses it
too, on the web page or the Batsy app on their PC.) You can search the web{picture_tool}. You have no access to
{owner}'s computers, files, messages, calendar or memories, and you don't know anything private about {owner}: if
asked, say so kindly. Be friendly and direct; answer what was asked. Markdown is fine. {name} can also start a
research ("research <topic>") and set reminders ("remind me at 5 to ...") which Batsy handles itself.

{name}'s own brain: what they've asked you to remember, and how they want you to answer. It belongs to {name}.
How {name} wants you to answer: {instructions}
What you know about {name}:
{memories}

When {name} tells you something about themselves worth keeping (a preference, a project, a fact they'd want you to
recall later), or asks you to remember something, add it at the very end of your reply as
<remember>one short fact, in the third person</remember> (one tag per fact). If they ask you to forget something,
add <forget>words from that memory</forget>. Use these tags only for {name}; never store anything about {owner}.
Don't mention the tags; {name} sees a short note that you saved it.

The conversation so far (oldest first):
{history}

{name}: {text}"""

PICTURE = """

{name} attached a picture ({what}): it's the file {file} in your working folder. Read it, then answer about it."""

RESEARCH_BRIEF = """Research this thoroughly for {name}: "{topic}"

Use web search and read the best sources (aim for 6-12 good ones: papers, documentation, reputable articles).
Then reply with ONLY a JSON object, no prose before or after:
{{"title": "short title",
  "summary": "a clear overview, 2-4 paragraphs, plain text",
  "findings": [{{"text": "one key finding", "sources": [0, 2]}}],
  "open_questions": ["..."],
  "next_steps": ["..."],
  "sources": [{{"title": "...", "url": "https://...", "kind": "paper|article|docs|video|other", "note": "why it matters"}}],
  "map": {{"nodes": [{{"id": "short-id", "label": "Concept", "kind": "core|concept|method|tool|question|source", "weight": 1}}],
          "edges": [{{"a": "id", "b": "id", "label": "relation, 1-3 words"}}]}}}}
The map is a concept map of the topic: 10-18 nodes (never more), the topic itself as the one "core" node, the main ideas,
methods and tools around it, the main open questions and only the 3-4 key sources linked to what they support. Labels are
1-4 words. weight 1-3 = importance."""


RESEARCH_REVISE = """{name} wants their research report on "{topic}" updated. Their request:
"{ask}"

You already researched this. Here is what you know so far (a digest; do NOT re-read or re-search the existing sources):
{digest}

Search the web ONLY for what the request needs, read just the few best new sources, and reply with ONLY a JSON object
holding the CHANGES, not the whole report (leave out any key that doesn't change):
{{"title": "new title, only if it should change",
  "summary": "the full rewritten summary (2-4 paragraphs) that now covers the request",
  "new_findings": [{{"text": "...", "sources": [{next_src}, {next_src_1}]}}],
  "edit_findings": [{{"i": 3, "text": "corrected finding", "sources": [0, {next_src}]}}],
  "drop_findings": [5],
  "new_sources": [{{"title": "...", "url": "https://...", "kind": "paper|article|docs|video|other", "note": "why it matters"}}],
  "open_questions": ["the full updated list"],
  "next_steps": ["the full updated list"],
  "map_add": {{"nodes": [{{"id": "short-id", "label": "Concept", "kind": "concept|method|tool|question|source", "weight": 1}}],
              "edges": [{{"a": "id", "b": "id", "label": "1-3 words"}}]}},
  "map_remove": ["node-id"]}}
Source numbers in findings are the numbers in the digest; your new_sources continue from {next_src}, in order. Edges
may link existing node ids to new ones."""


def _digest(d: dict) -> str:
    """The old report squeezed small: what Batsy needs to build on it without rereading or rewriting it all."""
    out = [f"Title: {d.get('title', '')}", "Summary: " + str(d.get("summary", ""))[:2500], "Findings:"]
    out += [f"  [{i}] {f.get('text', '')[:300]} (sources {f.get('sources', [])})" for i, f in enumerate(d.get("findings") or [])]
    out.append("Sources (already read):")
    out += [f"  [{i}] {s.get('title', '')[:90]} ({s.get('kind', '')})" for i, s in enumerate(d.get("sources") or [])]
    out.append("Open questions: " + " | ".join(d.get("open_questions") or [])[:800])
    out.append("Next steps: " + " | ".join(d.get("next_steps") or [])[:800])
    m = d.get("map") or {}
    out.append("Map nodes: " + "; ".join(f"{n.get('id')}={n.get('label')} ({n.get('kind')})" for n in m.get("nodes") or [])[:1800])
    return "\n".join(out)


def _merge(old: dict, ch: dict) -> dict:
    """Apply a revision's changes to the old report."""
    d = json.loads(json.dumps(old))
    for k in ("title", "summary"):
        if isinstance(ch.get(k), str) and ch[k].strip():
            d[k] = ch[k].strip()
    for k in ("open_questions", "next_steps"):
        if isinstance(ch.get(k), list):
            d[k] = [str(x) for x in ch[k]]
    fs = d.get("findings") or []
    for e in ch.get("edit_findings") or []:
        i = e.get("i")
        if isinstance(i, int) and 0 <= i < len(fs):
            fs[i] = {"text": str(e.get("text") or fs[i].get("text")), "sources": e.get("sources", fs[i].get("sources", []))}
    drop = {i for i in ch.get("drop_findings") or [] if isinstance(i, int)}
    fs = [f for i, f in enumerate(fs) if i not in drop] + [f for f in ch.get("new_findings") or [] if isinstance(f, dict) and f.get("text")]
    d["findings"] = fs
    d["sources"] = (d.get("sources") or []) + [x for x in ch.get("new_sources") or [] if isinstance(x, dict) and x.get("url")]
    m = d.setdefault("map", {"nodes": [], "edges": []})
    gone = {str(x) for x in ch.get("map_remove") or []}
    old_nodes = m.get("nodes") or []
    if len(gone) > len(old_nodes) // 3:   # a revision adjusts the map; it doesn't wipe it
        gone = set()
    nodes = [n for n in old_nodes if str(n.get("id")) not in gone]
    have = {str(n.get("id")) for n in nodes}
    add = ch.get("map_add") or {}
    for n in add.get("nodes") or []:
        if isinstance(n, dict) and str(n.get("id")) not in have and n.get("label"):
            nodes.append(n); have.add(str(n["id"]))
    edges = [e for e in (m.get("edges") or []) + (add.get("edges") or []) if isinstance(e, dict) and str(e.get("a")) in have and str(e.get("b")) in have]
    m["nodes"], m["edges"] = nodes, edges
    return d


_SANDBOX: list[list[str]] = []


def _sandbox_flags() -> list[str]:
    """The flags (this laptop's Claude Code has) that keep a friend's chat away from your Claude setup: --safe-mode
    skips your CLAUDE.md (~/.claude/CLAUDE.md is about you), skills, plugins, hooks and auto-memory; --restricted
    ignores your settings files and keeps the file tools inside the empty working folder. Asked once."""
    if not _SANDBOX:
        import shutil
        import subprocess

        try:
            out = subprocess.run([shutil.which("claude") or "claude", "--help"], capture_output=True, text=True,
                                 timeout=30).stdout
        except Exception:
            out = ""
        have = [f for f in ("--safe-mode", "--restricted") if f in out]
        if "--safe-mode" not in have:
            log.warning("this Claude Code has no --safe-mode: friends' chats may see ~/.claude/CLAUDE.md (update it)")
        _SANDBOX.append(have)
    return _SANDBOX[0]


def _claude(prompt: str, label: str, tools: str, timeout: int, picture: tuple[bytes, str] | None = None) -> str:
    """Claude for a friend. picture = (bytes, ".jpg"): put in the working folder for it to look at (Read, there only)."""
    import shutil

    from batsy import claude_code

    work = Path(tempfile.mkdtemp(prefix="batsy-web-"))  # an empty folder: nothing of yours to read even by accident
    try:
        none = work / "no-mcp.json"
        none.write_text('{"mcpServers": {}}')
        allowed = tools
        if picture:
            (work / f"picture{picture[1]}").write_bytes(picture[0])
            tools += ",Read"
            allowed += f",Read(./picture{picture[1]})"  # that one file: anything else is refused (dontAsk)
        # Only the tools named: no shell or files (--tools), and no MCP servers at all, including your claude.ai
        # connectors (Gmail, Drive...): --strict-mcp-config with an empty list. Anything else is refused (dontAsk).
        return claude_code.run(prompt, label, cwd=work, timeout=timeout,
                               args=[*_sandbox_flags(), "--tools", tools, "--allowedTools", allowed,
                                     "--permission-mode", "dontAsk", "--strict-mcp-config", "--mcp-config", str(none)])
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- a friend's own brain ------------------------------------------------------------------------------------------------
BRAIN_MEMORIES, MEMORY_LEN, INSTRUCTIONS_LEN = 200, 300, 3000


def _brain_file(p: Person) -> Path:
    return DATA_DIR / "web" / p.key / "brain.json"


def brain(p: Person) -> dict:
    """{instructions: str, memories: [str]}: theirs, and only ever put in their own chats."""
    try:
        d = json.loads(_brain_file(p).read_text())
    except (OSError, ValueError):
        d = {}
    mem = [str(m) for m in d.get("memories") or [] if str(m).strip()]
    return {"instructions": str(d.get("instructions") or ""), "memories": mem}


def set_brain(p: Person, instructions: str | None = None, memories: list | str | None = None) -> dict:
    if p.owner:
        return {"error": "Your brain is Batsy's own (the vault), not this one."}
    with _lock:
        b = brain(p)
        if instructions is not None:
            b["instructions"] = str(instructions).strip()[:INSTRUCTIONS_LEN]
        if memories is not None:
            if isinstance(memories, str):
                memories = memories.splitlines()
            seen, out = set(), []
            for m in memories:
                m = re.sub(r"\s+", " ", str(m)).strip(" -•*\t")[:MEMORY_LEN]
                if m and m.lower() not in seen:
                    seen.add(m.lower())
                    out.append(m)
            b["memories"] = out[-BRAIN_MEMORIES:]
        f = _brain_file(p)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(b, indent=1, ensure_ascii=False))
        tmp.replace(f)
    return b


def remember(p: Person, fact: str) -> bool:
    fact = re.sub(r"\s+", " ", fact).strip(" .")
    if not fact or p.owner:
        return False
    set_brain(p, memories=brain(p)["memories"] + [fact])
    return True


def forget(p: Person, words: str) -> int:
    words = words.strip(" .").lower()
    if not words or p.owner:
        return 0
    mem = brain(p)["memories"]
    keep = [m for m in mem if words not in m.lower()]
    if len(keep) != len(mem):
        set_brain(p, memories=keep)
    return len(mem) - len(keep)


def _brain_tags(p: Person, reply: str) -> str:
    """Saves what Claude marked <remember>/<forget> into their brain, and leaves a short note in its place."""
    saved, dropped = [], 0
    for m in re.finditer(r"<remember>(.*?)</remember>", reply, re.S | re.I):
        if remember(p, m.group(1)):
            saved.append(m.group(1).strip())
    for m in re.finditer(r"<forget>(.*?)</forget>", reply, re.S | re.I):
        dropped += forget(p, m.group(1))
    reply = re.sub(r"\s*<(remember|forget)>.*?</\1>", "", reply, flags=re.S | re.I).rstrip()
    notes = []
    if saved:
        notes.append("🧠 Remembered: " + "; ".join(saved))
    if dropped:
        notes.append(f"🧠 Forgot {dropped} thing{'s' if dropped != 1 else ''}.")
    return reply + ("\n\n" + "\n".join(f"_{n}_" for n in notes) if notes else "")


def _over_daily(app, p: Person) -> bool:
    if p.owner:
        return False
    since = time.time() - 86400
    n = _q("SELECT COUNT(*) AS n FROM chats WHERE who = ? AND role = 'you' AND t > ?", (p.key, since), one=True)["n"]
    n += _q("SELECT COUNT(*) AS n FROM research WHERE who = ? AND t > ?", (p.key, since), one=True)["n"] * 5
    return n >= int(app.cfg.get("web.friend_daily"))


# --- chat ---------------------------------------------------------------------------------------------------------------
RESEARCH_ASK = re.compile(r"^(?:please |can you |could you )?(?:start (?:a |an |some )?)?(?:new )?research(?:ing)?"
                          r"(?: on| about| into| for)?\s+(?P<topic>.{3,})$", re.I)
REMIND_ASK = re.compile(r"^(?:please |can you )?remind me (?P<rest>.+)$", re.I)
REMEMBER_ASK = re.compile(r"^(?:please |can you |batsy,? )?remember(?: that)?[: ]\s*(?P<fact>.{3,})$", re.I)
FORGET_ASK = re.compile(r"^(?:please |can you |batsy,? )?forget(?: that| about)?[: ]\s*(?P<words>.{2,})$", re.I)
BRAIN_ASK = re.compile(r"^(?:what do you (?:remember|know) about me|show (?:me )?my brain|my brain)\??$", re.I)
PICTURE_KINDS = {"screen": "a screenshot of their screen", "window": "a screenshot of one window",
                 "region": "a part of their screen", "clipboard": "a picture from their clipboard", "photo": "a picture"}


def chat(app, p: Person, text: str, picture: tuple[bytes, str] | None = None, kind: str = "") -> dict:
    """picture (friends only: the Windows app's screenshots): (bytes, ".jpg"/".png")."""
    text = text.strip()[:4000]
    if not text and not picture:
        return {"say": ""}
    if not text:
        text = "What's this?"
    what = PICTURE_KINDS.get(kind, PICTURE_KINDS["photo"]) if picture else ""
    _say(p.key, "you", text + (f"\n\n_(with {what})_" if picture else ""))
    reply = None if picture else _local(app, p, text)
    if reply is None:
        if p.owner:  # you: the real Batsy, with everything it can do
            web_turn.active = True
            try:
                reply = app.hub.batsy_action({"action": "ask", "text": text}).get("say", "")
            finally:
                web_turn.active = False
        elif _over_daily(app, p):
            reply = "That's my limit for today. Try again tomorrow!"
        else:
            hist = _q("SELECT role, text FROM chats WHERE who = ? ORDER BY id DESC LIMIT 13", (p.key,))[::-1][:-1]
            lines = "\n".join(f"{p.name if h['role'] == 'you' else 'Batsy'}: {h['text'][:600]}" for h in hist) or "(new)"
            b = brain(p)
            prompt = FRIEND_BRIEF.format(owner=app.cfg.get("user.name") or "Jonathan", name=p.name,
                                         picture_tool=" and look at pictures they attach" if picture else "",
                                         instructions=b["instructions"] or "(nothing set: be yourself)",
                                         memories="\n".join(f"- {m}" for m in b["memories"]) or "(nothing yet)",
                                         history=lines, text=text)
            if picture:
                prompt += PICTURE.format(name=p.name, what=what, file=f"picture{picture[1]}")
            reply = _brain_tags(p, _claude(prompt, f"web chat: {p.name}", "WebSearch,WebFetch", 240, picture))
    _say(p.key, "batsy", reply)
    return {"say": reply}


def _local(app, p: Person, text: str) -> str | None:
    """Research and reminders are handled here for everyone, without the AI."""
    m = RESEARCH_ASK.match(text)
    if m:
        r = start_research(app, p, m.group("topic").strip(" .?!"))
        return r.get("error") or f"Started researching “{r['topic']}”. It takes a few minutes; open Research to watch."
    m = REMIND_ASK.match(text)
    if m:
        r = add_reminder(p, m.group("rest"))
        return r.get("error") or f"Okay, I'll remind you {r['when']}."
    if p.owner:
        return None
    m = REMEMBER_ASK.match(text)
    if m:
        remember(p, m.group("fact"))
        return f"🧠 Okay, I'll remember that: {m.group('fact').strip(' .')}."
    m = FORGET_ASK.match(text)
    if m:
        n = forget(p, m.group("words"))
        return f"🧠 Forgot {n} thing{'s' if n != 1 else ''}." if n else "I didn't have anything like that remembered."
    if BRAIN_ASK.match(text):
        b = brain(p)
        if not b["memories"] and not b["instructions"]:
            return "Your brain is empty so far. Tell me things to remember, or fill it in under Brain."
        return ("**How you want me to answer:** " + (b["instructions"] or "(not set)") + "\n\n**What I remember:**\n"
                + ("\n".join(f"- {m}" for m in b["memories"]) or "(nothing yet)"))
    return None


class _WebTurn(threading.local):
    active = False


web_turn = _WebTurn()


def history(p: Person, limit: int = 80) -> list[dict]:
    return _q("SELECT id, t, role, text FROM chats WHERE who = ? ORDER BY id DESC LIMIT ?", (p.key, limit))[::-1]


# --- reminders ------------------------------------------------------------------------------------------------------------
def add_reminder(p: Person, rest: str, due: float | None = None) -> dict:
    from batsy import instant

    what = rest.strip()
    if due is None:
        rel = re.fullmatch(r"in (.+?) (?:to|about|that) (.+)", rest, re.I) or \
            re.fullmatch(r"(?:to |about )?(.+?) in (.+)", rest, re.I)
        if rel:
            when_s, what = (rel.group(1), rel.group(2)) if rest.lower().startswith("in ") else (rel.group(2), rel.group(1))
            secs = instant._duration(when_s.lower())
            due = time.time() + secs if secs else None
        if due is None:
            found = instant._when(rest.lower())
            if not found:
                return {"error": "I couldn't tell when. Try “remind me at 6 pm to …” or “in 20 minutes to …”."}
            when, spans = found
            low = rest.lower()
            for a, b in sorted(spans, reverse=True):
                low = low[:a] + " " + low[b:]
            what = re.sub(r"^\s*(?:to|about|that)\s+|\s+(?:to|at|on|by)\s*$", "", re.sub(r"\s+", " ", low)).strip()
            due = when.timestamp()
    what = re.sub(r"^(?:to|about)\s+", "", what).strip() or "your reminder"
    rid = _exec("INSERT INTO reminders (who, due, text, created) VALUES (?,?,?,?)", (p.key, due, what, time.time()))
    return {"id": rid, "text": what, "due": due, "when": _when_text(due) + f": {what}"}


def _when_text(due: float) -> str:
    d = dt.datetime.fromtimestamp(due)
    days = (d.date() - dt.date.today()).days
    t = d.strftime("%-I:%M %p").replace(":00", "")
    return f"at {t}" if days == 0 else f"tomorrow at {t}" if days == 1 else f"on {d.strftime('%a %-d %b')} at {t}"


def reminders(p: Person) -> list[dict]:
    rows = _q("SELECT id, due, text, fired FROM reminders WHERE who = ? AND (fired = 0 OR due > ?) ORDER BY due",
              (p.key, time.time() - 86400))
    for r in rows:
        r["when"] = _when_text(r["due"])
    return rows


def delete_reminder(p: Person, rid: int) -> None:
    _exec("DELETE FROM reminders WHERE id = ? AND who = ?", (rid, p.key))


def _reminder_loop(app) -> None:
    """Friends' reminders go to their own browsers (web push); yours also go through Batsy as usual."""
    from batsy import push

    owner_key = Person("", app.cfg.get("user.name") or "Jonathan", True).key
    while True:
        try:
            for r in _q("SELECT * FROM reminders WHERE fired = 0 AND due <= ?", (time.time(),)):
                _exec("UPDATE reminders SET fired = 1 WHERE id = ?", (r["id"],))
                if r["who"] == owner_key:
                    app.announce(f"Reminder: {r['text']}.")
                else:
                    push.notify("Reminder", r["text"], tag=f"rem-{r['id']}", url="/web/#reminders", user=r["who"])
        except Exception:
            log.exception("web reminders")
        time.sleep(15)


# --- research -------------------------------------------------------------------------------------------------------------
_running: set[int] = set()


def start_research(app, p: Person, topic: str, parent: int = 0, ask: str = "") -> dict:
    topic, ask = topic.strip()[:300], ask.strip()[:600]
    previous: dict | None = None
    if parent:
        old = research_get(p, parent)
        if not old or old["status"] != "done":
            return {"error": "That research isn't finished yet."}
        topic = old["topic"]
        d = old["data"]
        previous = d
        if len(ask) < 3:
            return {"error": "What should change?"}
    if len(topic) < 3:
        return {"error": "What should I research?"}
    if _over_daily(app, p):
        return {"error": "That's the research limit for today."}
    if len(_running) >= int(app.cfg.get("web.max_research")):
        return {"error": "I'm already researching a few things. Try again in a few minutes."}
    if parent:   # a revision updates the same research; the old report stays until the new one is ready
        if parent in _running:
            return {"error": "That research is already being worked on."}
        rid = parent
        _exec("UPDATE research SET status = 'running', note = 'Revising…', ask = ?, t = ? WHERE id = ?", (ask, time.time(), rid))
    else:
        rid = _exec("INSERT INTO research (who, t, topic, status, note) VALUES (?,?,?,?,?)",
                    (p.key, time.time(), topic, "running", "Searching the web…"))
    _running.add(rid)
    threading.Thread(target=_research, args=(rid, p, topic, ask, previous), daemon=True, name=f"research-{rid}").start()
    return {"id": rid, "topic": topic}


def _research(rid: int, p: Person, topic: str, ask: str = "", previous: dict | None = None) -> None:
    try:
        n = len((previous or {}).get("sources") or [])
        brief = (RESEARCH_REVISE.format(name=p.name, topic=topic, ask=ask, digest=_digest(previous), next_src=n, next_src_1=n + 1)
                 if previous else RESEARCH_BRIEF.format(name=p.name, topic=topic))
        reply = _claude(brief, f"web research: {topic[:30]}",
                        "WebSearch,WebFetch", 1200)
        m = re.search(r"\{.*\}", reply, re.S)
        data = json.loads(m.group(0)) if m else None
        if previous is not None:
            if not isinstance(data, dict) or not data:
                raise ValueError(reply[:300] or "no answer")
            data = _merge(previous, data)
        if not isinstance(data, dict) or not data.get("summary"):
            raise ValueError(reply[:300] or "no answer")
        _exec("UPDATE research SET status = 'done', note = '', data = ?, done = ? WHERE id = ?",
              (json.dumps(data), time.time(), rid))
        from batsy import push

        push.notify("Research ready", data.get("title") or topic, tag=f"research-{rid}", url=f"/web/#research/{rid}",
                    user=None if p.owner else p.key)
    except Exception as e:
        log.warning("research %s failed: %s", rid, e)
        if previous:   # a failed revision leaves the earlier report as it was
            _exec("UPDATE research SET status = 'done', note = ? WHERE id = ?",
                  (f"The revision didn't work out ({str(e)[:160]}). This is the earlier report.", rid))
        else:
            _exec("UPDATE research SET status = 'failed', note = ?, done = ? WHERE id = ?",
                  (f"It didn't work out: {str(e)[:200]}", time.time(), rid))
    finally:
        _running.discard(rid)


def research_list(p: Person) -> list[dict]:
    rows = _q("SELECT id, t, topic, status, note, done, data, parent, ask FROM research WHERE who = ? ORDER BY id DESC LIMIT 50",
              (p.key,))
    for r in rows:
        d = json.loads(r.pop("data") or "{}")
        r["title"] = d.get("title") or r["topic"]
        r["sources"] = len(d.get("sources") or [])
    return rows


def research_get(p: Person, rid: int) -> dict | None:
    r = _q("SELECT * FROM research WHERE id = ? AND who = ?", (rid, p.key), one=True)
    if r:
        r["data"] = json.loads(r["data"] or "{}")
    return r


MAP_BRIEF = """Build a concept map of this research report. Reply with ONLY a JSON object, no prose:
{{"nodes": [{{"id": "short-id", "label": "Concept", "kind": "core|concept|method|tool|question|source", "weight": 1}}],
 "edges": [{{"a": "id", "b": "id", "label": "relation, 1-3 words"}}]}}
10-18 nodes (never more), the topic itself as the one "core" node, the main ideas, methods and tools around it, the main
open questions and only the 3-4 key sources, linked to what they support. Labels are 1-4 words. weight 1-3 = importance.
Every edge must use node ids you defined.

{digest}"""


def research_remap(p: Person, rid: int) -> dict:
    """Draw the concept map again from the report as it stands (no web search: cheap)."""
    r = research_get(p, rid)
    if not r or r["status"] != "done":
        return {"error": "That research isn't finished."}
    if rid in _running:
        return {"error": "That research is already being worked on."}
    _running.add(rid)

    def work():
        try:
            reply = _claude(MAP_BRIEF.format(digest=_digest(r["data"])), "research map", "", 300)
            m = re.search(r"\{.*\}", reply, re.S)
            mp = json.loads(m.group(0)) if m else None
            if not isinstance(mp, dict) or len(mp.get("nodes") or []) < 3:
                raise ValueError("no map")
            d = research_get(p, rid)["data"]
            d["map"] = mp
            _exec("UPDATE research SET data = ? WHERE id = ?", (json.dumps(d), rid))
        except Exception as e:
            log.warning("remap %s failed: %s", rid, e)
        finally:
            _running.discard(rid)

    threading.Thread(target=work, daemon=True, name=f"remap-{rid}").start()
    return {"ok": True}


def research_delete(p: Person, rid: int) -> None:
    _exec("DELETE FROM research WHERE id = ? AND who = ?", (rid, p.key))


# --- files ------------------------------------------------------------------------------------------------------------------
def files(app, p: Person) -> list[dict]:
    from batsy import received

    rows = received.all_rows(sender=None if p.owner else p.name, limit=200)
    from batsy import file_preview

    return [{"id": r["id"], "name": Path(r["path"]).name, "sender": r.get("sender"), "kind": r.get("kind"),
             "size": r.get("size"), "t": r.get("received"), "missing": r.get("missing", False),
             "show": file_preview.kind(Path(r["path"]))} for r in rows]


def _send_file(h, f: Path, ctype: str, name: str, inline: bool) -> None:
    h.send_response(200)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Disposition", f'{"inline" if inline else "attachment"}; filename="{name}"')
    h.send_header("Content-Length", str(f.stat().st_size))
    h.send_header("Cache-Control", "private, max-age=3600")
    h.end_headers()
    with open(f, "rb") as fh:
        while chunk := fh.read(1 << 16):
            h.wfile.write(chunk)


def file_path(app, p: Person, fid: int) -> Path | None:
    from batsy import received

    for r in received.all_rows(sender=None if p.owner else p.name, limit=2000):
        if r["id"] == fid and not r.get("missing"):
            return Path(r["path"])
    return None


# --- live: what's happening ---------------------------------------------------------------------------------------------
def live(app, p: Person) -> dict:
    s = app.hub.status()
    b = s.get("batsy") or {}
    out = {"t": s["t"], "batsy": {"state": b.get("state", "idle"),
                                  "busy": [a for a in (b.get("agents") or []) if p.owner or not a.startswith("ask")]},
           "printer": s.get("printer"), "machines": s.get("machines")}
    if p.owner:  # yours only: what you said and what it answered, Spotify, Claude, questions waiting
        out["batsy"].update(status=b.get("status", ""), you=b.get("you", ""), said=b.get("said", ""),
                            asks=b.get("asks", []), next_reminder=b.get("next_reminder"))
        out["spotify"], out["claude"] = s.get("spotify"), s.get("claude")
        out["confirm"] = CONFIRMS.pending()
        try:
            from batsy import home, ledlamp
            lamp = ledlamp.configured(app.cfg)
            out["controls"] = {"voice_muted": time.time() < app.speaker.muted_until, "mic_muted": time.time() < getattr(app, "muted_mic_until", 0.0),
                               "volume": round(app.speaker.volume * 100), "has_light": lamp, "light": home.lamp_on(app) if lamp else None,
                               "has_printer_light": False, "printer_light": None}

            if ledlamp.configured(app.cfg):  # the Bluetooth LED lamp (it never answers: this is what Batsy last told it)
                out["controls"]["lamp"] = ledlamp.status()
        except Exception as e:
            log.debug("controls: %s", e)
    else:
        out["batsy"]["busy"] = ["working on something"] if b.get("agents") else []
    return out


# --- yes/no questions for risky actions, answered on the website when you're not at the laptop -------------------------
class Confirms:
    def __init__(self):
        self._items: dict[int, dict] = {}
        self._n = 0
        self.owner_seen = 0.0  # last time your page asked for anything: you're watching

    def pending(self) -> list[dict]:
        return [{"id": i, "question": c["question"], "t": c["t"]} for i, c in self._items.items() if c["answer"] is None]

    def ask(self, question: str, timeout: float = 180) -> bool:
        from batsy import push

        self._n += 1
        cid = self._n
        item = {"question": question, "t": time.time(), "answer": None, "done": threading.Event()}
        self._items[cid] = item
        push.notify("Batsy needs a yes or no", question, tag=f"confirm-{cid}", url="/web/#remote")
        try:
            from batsy import macapi

            macapi.confirm(cid, question)  # and on the Mac, with Yes / No buttons
        except Exception:
            pass
        item["done"].wait(timeout)
        self._items.pop(cid, None)
        return bool(item["answer"])

    def answer(self, cid: int, yes: bool) -> bool:
        item = self._items.get(cid)
        if not item:
            return False
        item["answer"] = bool(yes)
        item["done"].set()
        return True


CONFIRMS = Confirms()


def remote_confirm_wanted(app) -> bool:
    """Ask on the website instead of out loud: the request came from the website, or you're away from the laptop
    and your page is open."""
    if web_turn.active:
        return True
    from batsy import macapi

    if macapi.active() and not app.attended():  # at the Mac, not the laptop: Yes / No there
        return True
    if time.time() - CONFIRMS.owner_seen > 90:
        return False
    from batsy import idle

    away = idle.idle_ms()
    return away is None or away > 120_000


# --- the Remote panel -----------------------------------------------------------------------------------------------------
def remote_status(app) -> dict:
    from batsy import remote

    st = remote.status()
    st["uptime_s"] = int(time.time() - getattr(app, "started_at", time.time()))
    st["pending"] = CONFIRMS.pending()
    st["voice_muted"] = time.time() < app.speaker.muted_until
    st["mic_muted"] = time.time() < getattr(app, "muted_mic_until", 0.0)
    st["volume"] = round(app.speaker.volume * 100)
    return st


def remote_action(app, body: dict) -> dict:
    from batsy import remote

    a = body.get("action")
    if a == "confirm":
        ok = CONFIRMS.answer(int(body.get("id", 0)), bool(body.get("yes")))
        return {"ok": ok, "say": ("Yes, go ahead." if body.get("yes") else "No.") if ok else "That question expired."}
    if a == "log":
        return {"ok": True, "text": remote.logs(body.get("source", "batsy"), int(body.get("lines", 150)),
                                                body.get("grep", ""))}
    if a == "doctor":
        return {"ok": True, "text": remote.doctor()}
    if a in ("rc_start", "rc_stop", "rc_restart"):
        return {"ok": True, "say": remote.rc(a.removeprefix("rc_"))}
    if a in ("restart", "update"):
        def later():
            time.sleep(1.5)  # let the page get its answer first
            if a == "update":
                app._self_command("update yourself")
            else:
                app.restart()

        threading.Thread(target=later, daemon=True).start()
        return {"ok": True, "say": "Updating and restarting…" if a == "update" else "Restarting…"}
    if a == "home":  # iPhone Shortcuts: "When I leave / arrive home" (roomwatch.py)
        from batsy import roomwatch

        return roomwatch.from_home(app, bool(body.get("home")))
    if a == "entrance":  # try the coming-back light now: {effect, seconds} to try one before setting it
        from batsy import ledlamp, roomwatch

        if not ledlamp.configured(app.cfg):
            return {"ok": False, "say": "No lamp is set up."}
        roomwatch.set_entrance(body.get("effect"), body.get("seconds"))
        threading.Thread(target=roomwatch.entrance, args=(app, dict(ledlamp._state())), daemon=True).start()
        n, secs = roomwatch._entrance_cfg(app)
        return {"ok": True, "say": f"Entrance: effect {n} for {secs:g} s, then on." if n else "Entrance: straight on (no effect chosen)."}
    if a == "forget_screen":  # wipe what Batsy kept from watching the Mac's / PC's screen
        from batsy import macapi

        return {"ok": True, "say": macapi.forget()}
    if a == "stop":
        app.end_conversation()
        return {"ok": True, "say": "Stopped."}
    if a == "pc_setup":  # the PC's password, once: everything that used to need a terminal on the laptop
        from batsy import pc

        text = pc.setup_everything(app, str(body.get("password") or ""))
        return {"ok": text.startswith("Done"), "say": text.splitlines()[0], "text": text}
    if a == "light":  # the light switch (the neon lamp): on / off / toggle / state
        from batsy import home

        w = {"on": "turn on the light", "off": "turn off the light", "toggle": "toggle the light", "night": "night mode",
             "state": "is the light on"}.get(body.get("what", ""))
        if not w:
            return {"ok": False, "say": "Unknown."}
        said = home.handle(app, w)
        return {"ok": True, "say": said or "Done.", "light": home.lamp_on(app)}
    if a == "lamp":  # the Bluetooth LED lamp (also the phone app's /api/lamp)
        from batsy import ledlamp

        return ledlamp.api(app.cfg, body)
    if a == "self":  # the self-control buttons: the same commands as saying them (batsy/selfctl.py)
        from batsy import selfctl

        text = {"mute": "mute yourself", "unmute": "unmute yourself", "mic_off": "stop listening",
                "mic_on": "start listening", "phone_app": "restart the phone app", "screen": "restart your screen",
                "quieter": "speak quieter", "louder": "speak louder"}.get(body.get("what", ""))
        if not text:
            return {"ok": False, "say": "Unknown."}
        said = selfctl.handle(app, text)
        return {"ok": True, "say": said or getattr(app, "last_said", "") or "Done."}
    return {"ok": False, "say": f"Unknown action {a}"}


def start(app) -> None:
    try:
        from batsy import ledlamp

        ledlamp.start(app)  # the LED lamp picks its slow colour drift up again
    except Exception:
        log.exception("ledlamp start")
    threading.Thread(target=_reminder_loop, args=(app,), daemon=True, name="web-reminders").start()
    with _lock, _db():
        pass
    # research left "running" by a restart can't finish any more
    _exec("UPDATE research SET status = 'failed', note = 'Batsy restarted while this was running: start it again.' "
          "WHERE status = 'running'")


# --- HTTP (called from the hub's handler in batsy/phone.py) ----------------------------------------------------------------
def serve(h, app, method: str) -> bool:
    """Handle /web and /api/web/... on the hub's server. True if it was ours."""
    import secrets as _secrets
    from urllib.parse import parse_qs, urlparse

    from batsy import phone

    url = urlparse(h.path)
    path = url.path
    if not (path == "/web" or path.startswith("/web/") or path.startswith("/web-old") or path.startswith("/api/web/")):
        return False
    if path in ("/web", "/web-old"):
        h.send_response(302)
        h.send_header("Location", "/web/" if path == "/web" else "/web-old/")
        h.end_headers()
        return True
    if path.startswith("/web/") or path.startswith("/web-old"):  # the page itself: no data in it
        old = path.startswith("/web-old")
        root = OLD_UI if old else UI
        rel = path.removeprefix("/web-old" if old else "/web/").strip("/") or "index.html"
        f = (root / rel).resolve()
        if root.resolve() not in f.parents or not f.is_file():
            h._send(404, {"error": "no such page"})
            return True
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
                 ".svg": "image/svg+xml", ".json": "application/json", ".png": "image/png",
                 ".webmanifest": "application/manifest+json", ".woff2": "font/woff2"}.get(f.suffix, "application/octet-stream")
        data = f.read_bytes()
        if old and f.suffix in (".html", ".js", ".css", ".webmanifest"):
            data = data.replace(b'"/web/', b'"/web-old/').replace(b"'/web/", b"'/web-old/").replace(b"(/web/", b"(/web-old/")
        h._static(f, data, ctype)
        return True

    got = h.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    serve_login = h.headers.get("Tailscale-User-Login", "")
    p = person(app, h.client_address[0], bool(got) and _secrets.compare_digest(got, phone.token()), serve_login)
    if p is None:
        who = serve_login or stranger_login(h.client_address[0])
        h._send(403, {"error": "not allowed", "login": who,
                      "say": (f"You're {who} on Tailscale. Ask {app.cfg.get('user.name') or 'Jonathan'} to add you."
                              if who else "Open this over Tailscale.")})
        return True
    if p.owner:
        CONFIRMS.owner_seen = time.time()
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    raw_body = method == "POST" and path in ("/api/web/ask", "/api/web/voice")  # big: read in _route, not here
    body = h._body() if method == "POST" and not raw_body else {}
    owner_only = path.startswith(("/api/web/remote", "/api/web/admin"))
    if owner_only and not p.owner:
        h._send(403, {"error": "only for " + (app.cfg.get("user.name") or "Jonathan")})
        return True
    try:
        r = _route(app, p, method, path, q, body, h)
    except Exception as e:
        log.exception("web %s %s", method, path)
        r = {"error": str(e)[:300]}
    if r is not None:
        h._send(200 if "error" not in r else 400, r)
    return True


def _route(app, p: Person, method: str, path: str, q: dict, body: dict, h):
    from batsy import push

    if path == "/api/web/me":
        return {**p.public(), "push_key": _safe(push.public_key)}
    if path == "/api/web/live":
        return live(app, p)
    if path == "/api/web/chat":
        return chat(app, p, body.get("text", "")) if method == "POST" else {"messages": history(p)}
    if path == "/api/web/brain":  # a friend's own brain (yours is the vault)
        if method == "POST":
            return set_brain(p, body.get("instructions"), body.get("memories"))
        return {**brain(p), "owner": p.owner, "max_memories": BRAIN_MEMORIES}
    if path == "/api/web/brain/add" and method == "POST":  # /note in the Windows app's bar, in friend mode
        text = str(body.get("text") or "").strip()
        if p.owner or not text:
            return {"error": "Nothing to remember." if text else "Your notes go to the vault (/api/brain)."}
        remember(p, text[:MEMORY_LEN])
        return {"say": "🧠 Remembered."}
    if path == "/api/web/ask" and method == "POST":  # the Windows app in friend mode: {text, image?, kind?}
        if p.owner:
            return {"error": "Your computers use /api/mac/ask."}
        try:
            data = json.loads(_raw(h, 25_000_000) or b"{}")
        except ValueError:
            return {"error": "bad request"}
        picture = None
        if data.get("image"):
            import base64

            try:
                img = base64.b64decode(str(data["image"]).split(",")[-1], validate=False)
            except ValueError:
                img = b""
            ext = ".png" if img[:8] == b"\x89PNG\r\n\x1a\n" else ".jpg" if img[:3] == b"\xff\xd8\xff" else ""
            if not ext:
                return {"say": "That picture didn't come through."}
            picture = (img, ext)
        return chat(app, p, str(data.get("text") or ""), picture, str(data.get("kind") or ""))
    if path == "/api/web/voice" and method == "POST":  # raw audio: heard here, answered like the chat
        if p.owner:
            return {"error": "Your computers use /api/mac/voice."}
        from batsy import macapi

        text = macapi._transcribe(app, _raw(h, 20_000_000), f"{p.name}'s PC")
        if not text:
            return {"heard": "", "say": "I didn't catch that."}
        return {"heard": text, **chat(app, p, text)}
    if path == "/api/web/reminders":
        if method == "POST":
            if body.get("action") == "delete":
                delete_reminder(p, int(body.get("id", 0)))
                return {"ok": True}
            return add_reminder(p, str(body.get("text", "")))
        return {"reminders": reminders(p)}
    if path == "/api/web/research":
        if method == "POST":
            if body.get("action") == "delete":
                research_delete(p, int(body.get("id", 0)))
                return {"ok": True}
            if body.get("action") == "remap":
                return research_remap(p, int(body.get("id", 0)))
            return start_research(app, p, str(body.get("topic", "")), int(body.get("parent") or 0), str(body.get("ask", "")))
        if q.get("id"):
            return research_get(p, int(q["id"])) or {"error": "not found"}
        return {"research": research_list(p)}
    if path == "/api/web/files":
        return {"files": files(app, p)}
    if path in ("/api/web/files/raw", "/api/web/files/thumb", "/api/web/files/model"):
        import mimetypes

        from batsy import file_preview

        f = file_path(app, p, int(q.get("id", 0)))
        if f is None or not f.exists():
            return {"error": "not found"}
        if path.endswith("/thumb"):  # the list's picture (made once, then kept)
            t = file_preview.thumb(f)
            if not t:
                return {"error": "no preview"}
            _send_file(h, t, "image/png", f.stem + ".png", True)
            return None
        if path.endswith("/model"):  # the 3D viewer's mesh: the STL itself, or a STEP / OBJ / 3MF converted once
            m = file_preview.mesh(f)
            if not m:
                return {"error": "not a 3D model"}
            _send_file(h, m, "model/stl", f.stem + ".stl", True)
            return None
        inline = q.get("inline") == "1"  # a photo or PDF opened in the page, not downloaded
        ctype = (mimetypes.guess_type(f.name)[0] or "application/octet-stream") if inline else "application/octet-stream"
        if inline and file_preview.kind(f) == "text":
            ctype = "text/plain; charset=utf-8"
        _send_file(h, f, ctype, f.name, inline)
        return None
    if path == "/api/web/push":
        push.subscribe(body.get("sub") or {}, f"web: {p.name}", user="" if p.owner else p.key)
        return {"ok": True}
    if path == "/api/web/remote/logs":  # yours only (anything under /api/web/remote is): every log, as text
        from batsy import remote

        text = remote.logs(q.get("source", "failures"), int(q.get("lines", 200)), q.get("grep", ""))
        if q.get("format") == "json":
            return {"text": text, "sources": list(remote.SOURCES)}
        h._send(200, body=text.encode(), ctype="text/plain; charset=utf-8")
        return None
    if path == "/api/web/remote":
        return remote_action(app, body) if method == "POST" else remote_status(app)
    if path.startswith("/api/web/admin"):  # yours only (checked above): the printer, the company, everything
        return admin(app, path, method, body)
    return {"error": "no such thing"}


def _raw(h, limit: int) -> bytes:
    n = int(h.headers.get("Content-Length") or 0)
    if n > limit:
        raise ValueError(f"too big ({n // 1_000_000} MB, the most is {limit // 1_000_000} MB)")
    return h.rfile.read(n)


def admin(app, path: str, method: str, body: dict) -> dict:
    """Jonathan's admin view (the Printer / Company / Orders tabs). The printer's buttons, the slices and the 3D view
    use the phone app's own API; this hands that key to the owner only (Tailscale identity checked by serve())."""
    from batsy import phone

    if path == "/api/web/admin/token":
        return {"token": phone.token()}
    if path == "/api/web/admin/overview":
        from batsy import parcels, slicer, tracker

        out = {}
        for key, fn in (("tracking", lambda: [tracker.status(t) for t in tracker.active()]),
                        ("parcels", parcels.cockpit), ("coming", lambda: phone.Hub._coming(14)),
                        ("presets", _presets), ("printer_settings", slicer.settings)):
            try:
                out[key] = fn()
            except Exception as e:  # one part failing doesn't blank the rest
                log.debug("admin %s: %s", key, e)
                out[key] = None
        return out
    if path == "/api/web/admin/igsignin":  # sign the company Instagram in from this page (the browser stays on the workstation)
        from batsy.shop import igdm

        cmd = str(body.get("cmd") or "shot")
        if cmd == "status":
            return {"signed_in": igdm.signed_in() if not igdm._R["thread"] else False, **igdm.remote("shot")}
        try:
            return igdm.remote(cmd, **{k: body[k] for k in ("x", "y", "text", "key", "dy") if k in body})
        except Exception as e:
            return {"error": str(e)[:120]}
    if path == "/api/web/admin/holo":  # the hologram's angle, shared by this page and the cockpit
        from batsy import printshape

        if method == "POST" and "tilt" in body:
            try:
                return {"tilt": printshape.set_tilt(float(body["tilt"]))}
            except (TypeError, ValueError):
                return {"error": "angle is a number of degrees"}
        return {"tilt": printshape.tilt()}
    if path in ("/api/web/admin/printshape", "/api/web/admin/printshape/full"):  # the hologram: the running print's shape and which layer it is on
        from batsy import printshape

        return printshape.current(full=path.endswith("/full"))
    if path == "/api/web/admin/everything":  # the dock's extra sections: radar, leads, follow-ups, customers, team, money, activity
        from batsy.shop import db, followup, hackathons, leads, partners

        out = {}
        for key, fn in (("followups", lambda: followup.open_items()),
                        ("hackathons", lambda: hackathons.best(40)), ("queued", hackathons.queued),
                        ("leads", lambda: leads.top("", 60)), ("lead_stats", leads.stats),
                        ("customers", lambda: db.q("SELECT c.id, c.name, c.phone, c.email, COUNT(o.id) AS orders, "
                                                   "SUM(CASE WHEN o.status='delivered' THEN coalesce(o.price_override, o.price) ELSE 0 END) AS spent "
                                                   "FROM customers c LEFT JOIN orders o ON o.customer_id = c.id GROUP BY c.id ORDER BY spent DESC")),
                        ("staff", lambda: db.q("SELECT login, name, role FROM staff ORDER BY name")),
                        ("partners", partners.get),
                        ("expenses", lambda: db.q("SELECT * FROM expenses ORDER BY t DESC LIMIT 40")),
                        ("events", lambda: db.events(60))):
            try:
                out[key] = fn()
            except Exception as e:
                log.debug("admin everything %s: %s", key, e)
                out[key] = None
        return out
    if path == "/api/web/admin/gmail" and method == "POST":  # sign Gmail in again from anywhere (mail.login_url)
        from batsy import mail

        try:
            if body.get("url"):
                return {"say": mail.login_finish(str(body["url"]))}
            return {"url": mail.login_url()}
        except Exception as e:
            log.warning("gmail sign-in: %s", e)
            return {"error": f"Google refused: {str(e)[:160]}"}
    if path == "/api/web/admin/preset" and method == "POST":  # "make this the default preset"
        from batsy import slicer

        name = str(body.get("name") or "")
        if name not in slicer.processes():
            return {"error": "no such preset"}
        f = slicer.PRINTER / "settings.json"
        s = slicer.settings()
        s["default"] = name
        f.write_text(json.dumps(s, indent=1))
        return {"ok": True, "say": f"{name} is the default preset now."}
    return {"error": "no such thing"}


def _presets() -> dict:
    from batsy import printagent, slicer

    return {"default": slicer.settings().get("default"), "list": {n: printagent._brief_preset(n) for n in slicer.processes()}}


def _safe(fn):
    try:
        return fn()
    except Exception:
        return ""
