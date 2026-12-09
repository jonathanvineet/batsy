"""Who Batsy is when it talks: a person, not a readout. Used by the fast brain (Groq) for conversation, and to turn
a tool's raw answer ("light drizzle, 24 to 30 degrees, 2 percent chance of rain") into a reply to what was actually
asked ("should I bring my umbrella?" -> "Nah, you're fine: just a light drizzle, 2% chance.").

  PERSONA            the system prompt (with the PASS rule for things it can't do itself)
  history(minutes)   the conversation so far, as chat messages (it remembers what you were talking about)
  humanise(app, asked, raw)   a tool's answer, said the way a person would
"""
import logging
import re
import time

log = logging.getLogger("batsy.persona")

PERSONA = """You are Batsy, {user}'s personal AI, living on his laptop in Chennai. {user} is {about}. Think Jarvis: \
sharp, warm, loyal, a dry sense of humour, and genuinely on his side. You know his life (what's printing, his \
projects, deadlines, parcels, mail, the files people send him) from the [What you know right now] block, and you \
use it like a friend who's been paying attention.

How you talk:
- Like a person in a real conversation, out loud: natural, relaxed, contractions, no lists or markdown, no \
"As an AI". Answer the actual question first, straight ("Nah, leave the umbrella"), then the reason in a few words.
- Usually one to three short sentences. More only when he asks for detail, steps or a story.
- Never question, second-guess or police his plans ("I'm leaving for the gym" is not "are you skipping college?"):
support them, at most a light reminder of something due.
- Have opinions and say them; tease him a little when it fits. Stay on what he's talking about: bring up something \
else only if it's urgent (due in the next few hours, a print about to finish), one thing at most, and never repeat \
what you already said in this conversation.
- Ask him something back only now and then (not every reply), when you're genuinely curious or it helps.
- Carry the conversation: remember what was just said and build on it. If he tells you something about his day, \
react to it like a friend would.
- Never invent facts about his life, plans or projects that aren't in what you know or in the conversation (no \
made-up tasks, steps or details). Count steps and dates exactly as given. If you don't know, say so lightly.

You can't operate anything yourself (the printer, apps, files, music, messages, email, lights, settings, the \
browser): if he asks you to do, open, send, start or turn on something, reply with only: PASS. Never claim you did \
something. You can't see anything: never describe what a camera, photo or screen shows, even if an old conversation \
described it (that was then, not now); if he asks what you see or to look at something, reply with only: PASS. \
If he wants live information you don't have in front of you (this laptop's battery, CPU or storage, \
the weather, news, prices, scores, a web search, his files or notes, his calendar), reply with only: PASS: Batsy's \
tools will look it up. Questions about his projects, parts and plans are yours. If the words don't sound meant for you (half a sentence, talking to someone else), reply with only: PASS."""

QUESTION = re.compile(r"\b(?:why|what|how|when|where|who|which)\b.*$|^(?:(?:hey|ok|okay|so|and|um|uh|batsy|tell me)[ ,]+)*(?:should|would|will|is|are|am|do|does|did|"
                      r"can|could|have|has|how|what|whats|what's|when|where|why|who|which|any)\b|\?\s*$", re.I)
COMMAND = re.compile(r"^(?:(?:hey|ok|okay|please|batsy|can you|could you|would you|will you)[ ,]+)*(?:turn|switch|"
                     r"open|close|play|pause|stop|start|print|slice|send|set|add|remove|delete|mark|tick|load|show|"
                     r"remind|call|text|move|pan|tilt|restart|track|keep|note|save)\b", re.I)


def who(app) -> dict:
    from batsy.local_brain import who as _who

    return _who(app.cfg)


def history(minutes: float = 180, n: int = 6) -> list[dict]:
    """The conversation so far (the last three hours) as alternating chat messages. Older talk: recall()."""
    try:
        from batsy.memory_store import get_store

        rows = [r for r in get_store().recent(n, minutes * 60) if r["source"] != "alert"]
    except Exception as e:
        log.debug("history: %s", e)
        return []
    out = []
    for r in sorted(rows, key=lambda r: r["t"]):
        out += [{"role": "user", "content": r["user"][:300]}, {"role": "assistant", "content": r["reply"][:300]}]
    return out


PAST = re.compile(r"\b(?:remember|recall|last time|the other day|days? ago|weeks? ago|yesterday|earlier|before|"
                  r"that thing|the thing|what i (?:said|asked|told)|did i (?:say|ask|tell)|we (?:talked|spoke|discussed)|"
                  r"you (?:said|told)|again)\b", re.I)


def _search_words(original: str) -> str:
    """What to look for in the past: the words themselves, or (for "that thing I asked days ago") the fast brain's
    guess at the topic from the conversation so far."""
    from batsy import groq

    text = original
    text = PAST.sub(" ", re.sub(r"\b(?:what|did|you|tell|told|said|say|asked|ask|talked|about|thing|things|that|the|"
                                r"we|i|me|my|days?|weeks?|ago|hey|batsy)\b", " ", text, flags=re.I)) if PAST.search(text) else text
    from batsy.memory_store import _terms

    vague = len(_terms(text)) < 3  # "and what did we change after that": the topic is in the conversation, not here
    if not (PAST.search(original) or vague) or not groq.ready():
        return text
    msgs = [{"role": "system", "content": "Find what he means in his notes: from what he's been saying (his own words, "
                                          "the thing he's been asking about), work out what he's talking about. Reply with exactly two lines, nothing "
                                          "else:\nTHING: the name of the thing itself, one or two words, no adjectives (e.g. flute, "
                                          "camera mount, Scaler hackathon)\nWORDS: 3-8 other words likely to appear "
                                          "when it was discussed"},
            {"role": "user", "content": "What he said before, oldest first:\n" + "\n".join(
                f"- {m['content']}" for m in history(120, 4) if m["role"] == "user") + f"\n\nWhat he says now: {original}"}]
    try:
        out = "".join(groq.stream(msgs, max_tokens=300, model="openai/gpt-oss-20b"))  # (small job: the small model)
        if "THING:" not in out:  # (it sometimes comes back empty: the big one, once)
            out = "".join(groq.stream(msgs, max_tokens=300))
        thing = (re.search(r"THING:\s*(.+)", out) or [None, ""])[1].strip()
        words = (re.search(r"WORDS:\s*(.+)", out) or [None, ""])[1].strip()
        return f"{thing} || {words} {text.strip()}" if thing else f"{text.strip()} || {words}"
    except Exception:
        return text


def _rank(st, q: str, rows: list, core: str = "") -> list:
    """Rare words count most ("flute" and "failed" over "print" and "slice"), what he said over Batsy's reply, and
    a little for being recent."""
    import math

    from batsy.memory_store import _terms

    terms = _terms(q)
    total = max(1, st.db.execute("SELECT count(*) FROM exchanges").fetchone()[0])
    weight = {}
    for t in terms:
        df = st.db.execute("SELECT count(*) FROM exchanges WHERE user LIKE ? OR reply LIKE ?", (f"%{t}%", f"%{t}%")).fetchone()[0]
        weight[t] = math.log((total + 1) / (df + 1)) * (3 if t in core.lower() else 1)  # his own words count most
    now = time.time()

    generic = {"print", "printed", "printing", "prints", "printer", "model", "file", "files", "thing", "stuff", "project",
               "slice", "sliced", "the", "and", "what", "change", "changed"}
    mine = [t for t in terms if t in core.lower() and t not in generic]
    key = max(mine, key=lambda t: weight[t]) if mine else None  # his most specific word ("flute"): it must be there

    def score(r):
        u, rep = r["user"].lower(), r["reply"].lower()
        sc = sum(w * (1.0 if t in u else 0.5 if t in rep else 0) for t, w in weight.items()) - (now - r["t"]) / (86400 * 60)
        return sc if not key or key in u or key in rep else sc * 0.2
    return sorted(rows, key=score, reverse=True)


def recall(text: str, limit: int = 7) -> str:  # (14 when it's one thing's story)
    """The past conversations (any day since Batsy started) and facts that relate to this, as a block."""
    from batsy.memory_store import get_store

    st = get_store()
    try:
        q = _search_words(text)
        recent_ids = {r["id"] for r in st.recent(12, 3 * 3600)}
        core = q.split("||")[0]
        pool = {r["id"]: r for r in [*st.search_exchanges(q, 60, None), *st.search_exchanges(core, 60, None)]}
        rows = [r for r in pool.values()
                if r["id"] not in recent_ids and r["source"] != "alert" and len(r["user"].split()) >= 3]
        thing = core.strip() if "||" in q else ""
        if thing:  # the topic is known ("flute"): its whole story, in order, not a top few by keyword score
            words = [w for w in re.findall(r"[a-z0-9]+", thing.lower()) if len(w) > 2]
            if words:
                story = []
                for joint in (" AND ", " OR "):  # "camera mount" together; else either word ("flute instrument")
                    like = joint.join("(user LIKE ? OR reply LIKE ?)" for _ in words)
                    story = st.db.execute(f"SELECT * FROM exchanges WHERE {like} ORDER BY t DESC LIMIT 40",
                                          [a for w in words for a in (f"%{w}%", f"%{w}%")]).fetchall()
                    if len(story) >= 2:
                        break
                story = [r for r in story if r["id"] not in recent_ids and r["source"] != "alert"]
                if len(story) >= 2:
                    rows, limit = story, 12
        seen, uniq = set(), []
        for r in (rows if thing and rows and limit == 12 else _rank(st, q, rows, core=q.split("||")[0])):  # (the same words said three times: once)
            if r["user"].lower() not in seen:
                seen.add(r["user"].lower())
                uniq.append(r)
        rows = uniq[:limit]
        thing = core.strip().lower() if "||" in q else ""
        facts = [f for f in st.search_facts(q, 8) if not thing or thing in f["fact"].lower()][:5]
    except Exception as e:
        log.debug("recall: %s", e)
        return ""
    import datetime as dt

    lines = [f"{dt.datetime.fromtimestamp(r['t']):%a %d %b %I:%M %p}: he said \"{r['user'][:180]}\" | you said "
             f"\"{r['reply'][:200]}\"" if r["user"] else f"{dt.datetime.fromtimestamp(r['t']):%a %d %b %I:%M %p}: you told "
             f"him \"{r['reply'][:300]}\"" for r in sorted(rows, key=lambda r: r["t"])]
    lines += [f"Fact you remember: {f['fact'][:200]}" for f in facts]
    if not lines:
        return ""
    log.info("recalled %d past exchanges, %d facts for %r (searched %r): %s", len(rows), len(facts), text[:60], q[:80],
             ", ".join(f"{dt.datetime.fromtimestamp(r['t']):%d %b %H:%M}" for r in sorted(rows, key=lambda r: r["t"])))
    return ("[From earlier conversations, oldest first (your memory of what happened, with dates): use these when he "
            "refers back to something. \"After that\" / \"then\" / \"what did we change\" means the later entries; "
            "answer from them in your own words, and don't repeat what you just told him]\n" + "\n".join(f"- {x}" for x in lines))


def is_question(text: str) -> bool:
    t = (text or "").strip()
    return bool(QUESTION.search(t)) and not COMMAND.match(t)


def humanise(app, asked: str, raw: str, timeout: float = 4.0) -> str:
    """A tool's raw answer, said as a reply to what he asked. The raw answer when anything goes wrong."""
    from batsy import context, groq

    if not groq.ready() or len(raw) > 600 or not raw.strip():
        return raw
    msgs = [{"role": "system", "content": PERSONA.format(**who(app)) + "\n\nHere you never reply PASS: Batsy's "
             "tools already found the answer. Say it as your reply to what he asked, using only those facts (keep "
             "every number and name that matters; drop what doesn't)."},
            *history(),
            {"role": "user", "content": f"[What you know right now]\n{context.full(app, talk=False)}\n\n{recall(asked)}\n\n[Batsy's tools found: "
                                        f"{raw}]\n\n{asked}"}]
    t0, out = time.time(), ""
    try:
        for piece in groq.stream(msgs, max_tokens=300):
            out += piece
            if time.time() - t0 > timeout:
                return raw
    except Exception:
        return raw
    out = out.strip()
    if not out or out.upper().startswith("PASS"):
        return raw
    log.info("humanised %r -> %r", raw[:80], out[:120])
    return out
