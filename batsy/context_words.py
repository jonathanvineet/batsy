"""The names in your life right now, so Batsy hears them right: what you're tracking (QoreChain, Scaler, Wispr), the
people and things in your open to-dos (Noel John), who sends you files (Karan, Rehaan), the models you've had sent,
and the sites you've been on.

  names()        those names, fresh every minute
  hotwords()     a short list to bias the speech recogniser toward while it decodes (fewer mishearings at all)
  correct(text)  afterwards: a phrase that *sounds* like one of them becomes it ("core chain" -> "QoreChain",
                 "scalar hackathon" -> "Scaler hackathon"). By sound (voice/topics.sound_key), and only to names you
                 have right now, so normal words are left alone.
"""
import datetime as dt
import logging
import re
import time
from pathlib import Path

log = logging.getLogger("batsy.context")
EDGE = {"the", "a", "an", "to", "my", "of", "in", "on", "for", "and", "is", "it", "i", "am", "at", "with", "from", "that"}
_cache: dict = {"t": 0.0, "names": []}
WORKSPACE = Path.home() / "Batsy"
# words that look like names (capitalised) in a to-do but aren't the point of it
PLAIN = {"Deliver", "Make", "Call", "Buy", "Send", "Print", "Slice", "Submit", "Finish", "Pay", "Book", "Email", "Round",
         "Registrations", "Registration", "Submission", "Event", "The", "Fix", "Check", "Reply", "Meet", "Ask", "IST",
         "Two", "Day", "Professional", "Development", "Programme", "From", "On", "For", "Get", "Clean", "Return"}


def _todo_names() -> list[str]:
    from batsy.memory_store import get_store

    st = get_store()
    out = []
    for k in range(-2, 8):
        for r in st.agenda_for((dt.date.today() + dt.timedelta(days=k)).isoformat()):
            if r["done"]:
                continue
            if re.search(r"\([^)]*\)\s*$", r["text"]):
                continue  # a tracked thing's date ("... (QoreChain Developer Fest)"): its name comes from the tracker
            text = r["text"]
            for m in re.finditer(r"\b[A-Z][\w]+(?:'s)?(?:\s+[A-Z][\w]+(?:'s)?)*", text):
                words = [w.removesuffix("'s") for w in m.group(0).split() if w.removesuffix("'s") not in PLAIN]
                if words:
                    out.append(" ".join(words))
    return out


HINTS: dict[str, set[str]] = {}  # name -> words that show you mean it ("hackathon" for Scaler)


def _tracking_names() -> list[str]:
    from batsy import tracker

    out = []
    for t in tracker.active():
        before = len(out)
        b = t.get("brand") or ""
        # the brand as written in its name (QoreChain, not qorechain); otherwise its unusual words, as written
        if b:
            out.append(next((w for w in t["name"].split() if w.lower() == b), b.capitalize()))
        for w in re.findall(r"[A-Za-z][\w]+", t["name"]):
            if w.lower() not in tracker.GENERIC | tracker.KINDS | tracker.STOP and len(w) >= 4:
                out.append(w)
        out += [v.capitalize() for k, v in tracker.HEARD.items() if v in t["keywords"]]
        hint = {w for w in re.findall(r"[a-z]+", t["name"].lower())} | tracker.KINDS | {"tracking", "deadline", "submission"}
        for n in out[before:]:
            HINTS[n] = hint
    return out


def _people() -> list[str]:
    inbox = WORKSPACE / "inbox"
    try:
        return [p.name for p in inbox.iterdir() if p.is_dir() and p.name[0].isalpha() and p.name != "Jonathan"
                and len(p.name) >= 3]
    except OSError:
        return []


def _models(limit: int = 10) -> list[str]:
    """Recently sent models, by the words in their names ("SingleFlute_F_Sharp" -> "Single Flute")."""
    try:
        files = sorted((p for p in (WORKSPACE / "inbox").rglob("*") if p.suffix.lower() in (".stl", ".3mf", ".step",
                                                                                              ".stp", ".obj")),
                       key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    except OSError:
        return []
    out = []
    for f in files:
        words = re.findall(r"[A-Z]?[a-z]{3,}", re.sub(r"[_\-.]", " ", f.stem))
        out += [w.capitalize() for w in words[:2]]
    return out


def _sites() -> list[str]:
    from batsy import browser, tracker

    try:
        return [b.capitalize() for b in dict.fromkeys(tracker.brand(r["url"]) for r in browser.recent(24 * 60, 40)) if b]
    except Exception:
        return []


_words: set[str] = set()


def _dictionary() -> set[str]:
    """Everyday English words (lower-case entries only, so names like Karan aren't in it)."""
    if not _words:
        try:
            _words.update(w for w in Path("/usr/share/dict/words").read_text(errors="ignore").split() if w.islower())
        except OSError:
            _words.add("")
    return _words


EXTRA = Path.home() / ".local/share/batsy/lexicon_extra.json"
SEED = ["Raghav", "Rehaan", "Karan", "Adlin", "Centrale Nantes", "Deepak", "Krippe"]  # (names he typed or said that no source has)


def _company_names() -> list[str]:
    """Customers and what's in the orders ("Adlin", "Clamp Body", "Deepak probe"), even the cancelled."""
    from batsy.shop import db

    out = [c["name"] for c in db.q("SELECT name FROM customers") if c["name"]]
    for o in db.q("SELECT title FROM orders"):
        t = re.sub(r"^[A-Za-z]+'s set: ", "", o["title"]).replace(" turned", "")
        out += [re.sub(r"^\d+× ", "", p).strip() for p in t.split(",")]
    out += [n.split()[0] for n in list(out) if " " in n and len(n.split()[0]) >= 4 and n[0].isupper()]  # "Bennett" as well as "Bennett Valentina"
    return [x for x in out if x and len(x) >= 3]


def _call_names() -> list[str]:
    import json

    out = []
    for f in sorted((Path.home() / ".local/share/batsy/calls").glob("*.json"), key=lambda p: -p.stat().st_mtime)[:30]:
        try:
            nm = json.loads(f.read_text()).get("name")
        except (OSError, ValueError):
            continue
        if nm and nm not in out:
            out.append(nm)
    return out


def _contacts() -> list[str]:
    """The phone's saved names (cached a day by phonecall.contact_names): first names and full names."""
    from batsy import phonecall

    out = []
    for n in phonecall.contact_names():
        toks = n.split()
        if all(len(w) >= 3 for w in toks) and 2 <= len(toks) <= 3:
            out.append(n)  # ("Vineet M" is not a phrase to swap a spoken "Vineet" for)
        if len(toks[0]) >= 4 and toks[0] not in out:
            out.append(toks[0])
    return out[:400]


def _learned() -> list[str]:
    import json

    try:
        return json.loads(EXTRA.read_text())
    except (OSError, ValueError):
        return []


def learn(text: str) -> None:
    """Names he TYPES are right by definition (the phone app, the keyboard): kept, so speech is corrected toward
    them ("raghav's company" typed once, and "Rahab's" is Raghav from then on)."""
    import json

    plain = _dictionary()
    have = {n.lower() for n in names()} | {n.lower() for n in _learned()}
    new = []
    for m in re.finditer(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-z]{3,})(?:'s)?\b", text):
        w = m.group(1)
        if w.lower() not in plain and w.lower() not in have and w not in PLAIN:
            new.append(w)
    if new:
        keep = (_learned() + new)[-200:]
        EXTRA.write_text(json.dumps(keep))
        _cache["t"] = 0.0
        log.info("lexicon: learned %s", ", ".join(new))


def names() -> list[str]:
    if time.time() - _cache["t"] < 60:
        return _cache["names"]
    out: list[str] = []
    out += SEED
    for part in (_tracking_names, _todo_names, _people, _models, _sites, _company_names, _call_names, _contacts, _learned):
        try:
            out += part()
        except Exception as e:
            log.debug("context %s: %s", part.__name__, e)
    seen, keep = set(), []
    plain = _dictionary()
    for n in out:
        if " " not in n and n.lower() in plain and n not in _people() and n not in HINTS:
            continue  # "Camera", "Workshop": everyday words, they'd swallow what you actually said
        if len(n) >= 3 and not n.isdigit() and n.lower() not in seen:
            seen.add(n.lower())
            keep.append(n)
    _cache.update(t=time.time(), names=keep)
    return keep


def hotwords(limit: int = 20) -> list[str]:
    return names()[:limit]


# Phrases the recogniser keeps getting wrong in the same way (heard on the real microphone). Each fix is an unambiguous
# command word or two, never a name: names are matched by sound below.
ALIASES = [
    (r"\b(?:come in|government|comment|comet|commute|commuted|commit in) and (push|pull)\b", r"commit and \1"),
    (r"\b(?:come in|government|comment|comet|commuted) (?:all|everything)\b", "commit all"),
    (r"\bprivate (?:model|mod|mold|mood)\b", "private mode"),
    (r"\b(?:co|c o|s t l|stl) file\b", "STL file"),
    (r"\b(?:you can|can you) watch (?:again|me again)\b", "you can watch again"),
    (r"\bstart (?:the )?print(?:ing)? (?:the )?(?:latest|last) (?:place|plate|slice)\b", "print it"),
]


def aliases(text: str) -> str:
    for rx, rep in ALIASES:
        text = re.sub(rx, rep, text, flags=re.I)
    return text


def correct(text: str) -> str:
    """Swap a misheard phrase for the name it sounds like, from the names you have right now."""
    text = aliases(text or "")
    from batsy import heard

    text = heard.fix(text)  # "music had thirty buttons" -> "music at thirty percent"
    try:
        from batsy import understand

        text = understand.resolve_slots(text)  # "a bannet order": the word beside "order" can only be a customer
    except Exception as e:
        log.debug("slots: %s", e)
    from rapidfuzz import fuzz

    from batsy.voice.topics import sound_key

    if not text:
        return text
    first = {n.split()[0].lower() for n in (_company_names() + _call_names() + SEED) if n and n[0].isupper() and len(n.split()[0]) >= 4}
    if first:  # "Claude Rehaan and tell him..." is "call Rehaan" (Claude is never a verb)
        text = re.sub(rf"(?i)\b(?:claude|cloud|clawed|cold|cool) (?=(?:{'|'.join(map(re.escape, first))})\b)", "call ", text)
    cands = [(n, sound_key(n).replace(" ", "")) for n in names()]
    cands = [(n, k) for n, k in cands if len(k) >= 4]
    if not cands:
        return text
    words = text.split()
    out, i = [], 0
    while i < len(words):
        best = None
        for size in (3, 2, 1):  # the longest phrase that sounds like a name
            if i + size > len(words):
                continue
            chunk = words[i:i + size]
            if size > 1 and re.sub(r"\W", "", chunk[0].lower()) in EDGE or re.sub(r"\W", "", chunk[-1].lower()) in EDGE:
                continue  # never swallow "the", "to", "my" into a name
            core = re.sub(r"[^\w' ]", "", " ".join(chunk))
            key = sound_key(core).replace(" ", "")
            if len(key) < 4:
                continue
            lower = {w.lower().strip(".,?!") for w in words}
            for n, k in cands:
                if size == 1 and core.lower() in _dictionary() and HINTS.get(n) and not (HINTS[n] & lower):
                    continue  # "a scalar field" stays; "the scalar hackathon" is Scaler
                if core.lower().replace(" ", "") == n.lower().replace(" ", ""):
                    best = best or (n, size, 101)
                    continue
                score = fuzz.ratio(key, k)
                if size == 1 and core.lower() in _dictionary() and score < 92 and not (HINTS.get(n) and HINTS[n] & lower):
                    continue  # an everyday word ("internal") is not swapped for a name that only nearly sounds like it
                if score >= (80 if size == 1 and len(k) >= 5 else 92 if size == 1 else 86) and abs(len(key) - len(k)) <= 2 and (not best or score > best[2]):
                    best = (n, size, score)
            if best:
                break
        if best and best[2] <= 100:
            tail = re.search(r"[^\w']+$", words[i + best[1] - 1])
            out.append(best[0] + (tail.group(0) if tail else ""))
            i += best[1]
        else:
            out.append(words[i])
            i += 1
    fixed = commands(" ".join(out))
    try:
        from batsy import understand

        fixed = understand.repair(fixed)  # the shape of the sentence picks the verb; repeats teach confusions
        understand.note(fixed)
    except Exception as e:
        log.debug("understand: %s", e)
    if fixed != text:
        log.info("heard (context): %s  ->  %s", text, fixed)
    return fixed


# What the microphone makes of the company's command words, heard on the real microphone (2026-12-21): "quote" -> court/fort,
# "slice" -> slides in, "send" -> sen, "invoice" -> revoice/envoys/Arduino. Only used when a customer is named in the sentence,
# so everyday speech is never rewritten.
_CMD_WORDS = {
    "quote": r"court|fort|quot|cote|coat|quota|code",
    "slice": r"slides?|slight|slyce|sly|slicing",
    "send": r"sen|send|cend|sand|sent",
    "invoice": r"(?:in|en|re|an)?voi?c(?:e|es)|envoys?|invoys?|invoke|in ?voice|invoices",
    "confirm": r"conform|confirms?|can firm",
    "deliver": r"delivery|delivered|deliver",
    "group": r"group|grouped|grope",
}


def commands(text: str) -> str:
    """Put the right command word back when a customer is named ("Court Henrita for 300" -> "Quote Henrita for 300")."""
    try:
        first = {n.split()[0].lower() for n in _company_names() if n and len(n.split()[0]) >= 4}
    except Exception:
        return text
    low = {w.lower().strip(".,?!'s") for w in text.split()}
    if not (first & low) and not re.search(r"(?i)\b(?:pd-\d{4}-\d{3}|order|invoice|invoices|envoys?|revoice)\b", text):
        return text
    if not first & {w.rstrip("s") for w in low} and not (first & low) and not re.search(r"(?i)\bpd-\d", text):
        # no customer or order code in the sentence: only the clear "order" cases below
        pass
    words = text.split()
    for i, w in enumerate(words):
        bare = re.sub(r"[^\w]", "", w.lower())
        if i == 0:   # the first word is the verb
            for cmd, rx in _CMD_WORDS.items():
                if cmd in ("send", "quote", "slice", "confirm", "deliver", "group") and re.fullmatch(rx, bare) and bare != cmd:
                    words[i] = (cmd.capitalize() if w[:1].isupper() else cmd) + re.sub(r"^\w+", "", w)
                    break
        elif re.fullmatch(_CMD_WORDS["invoice"], bare) and bare != "invoice":
            words[i] = "invoice" + re.sub(r"^\w+", "", w)
    return " ".join(words)
