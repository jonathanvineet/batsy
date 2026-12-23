"""The context engine: what the sentence MUST be, given the shape it has and what is going on in the shop.

The microphone's words are never trusted blindly and never rewritten blindly. After the names are fixed by sound
(context_words.correct), this is the last stage of the voice pipeline:

  raw text (Parakeet / the Mac)  ->  heard.fix (numbers)  ->  lexicon.fix  ->  names by sound  ->  repair()  ->  Batsy

repair() does three things, each only when the evidence is strong:

  1. FRAMES   a sentence with a customer in it has a shape, and the shape allows few verbs:
                 <verb> Henrita for 300                       only "quote"
                 <verb> Henrita('s) invoice (to|in the group)  "send" or "make"
                 <verb> (in|the) Henrita('s) order|file|print  "slice", "confirm", "open", "show"
              The word in the verb slot is replaced by the allowed verb it sounds most like ("Court" -> quote, "Sen" ->
              send, "Slides in" -> slice, "Pop and" -> slice). A word that already is a command is left alone.
  2. CONFUSIONS  you say it twice and the second time one word differs: if that word is a command or a name, the pair is
              remembered; seen twice, it is applied from then on ("fort" -> "quote" even without a frame).
  3. THE LOG   every change is written to heard_log.jsonl (what came in, what went out, which stage) so mishearings can be
              counted and the frames improved with real data (`batsy heard`).

It never invents a name, never changes a number, and leaves any sentence that has no customer, order code or invoice word
in it exactly as it was.
"""
import json
import logging
import re
import time
from pathlib import Path

log = logging.getLogger("batsy.understand")
DATA = Path.home() / ".local/share/batsy"
LOG = DATA / "heard_log.jsonl"
CONFUSIONS = DATA / "confusions.json"

# every command word Batsy's company side understands at the start of a sentence (a sentence starting with one is fine)
KNOWN = {"quote", "slice", "send", "confirm", "deliver", "print", "open", "show", "make", "build", "check", "cancel",
         "reprint", "pause", "resume", "stop", "start", "what", "whats", "what's", "is", "are", "how", "when", "who", "why",
         "do", "does", "did", "can", "could", "tell", "give", "get", "list", "find", "set", "mark", "move", "add", "attach",
         "remove", "delete", "update", "change", "post", "share", "call", "text", "message", "remind", "order", "price",
         "invoice", "status", "yes", "no", "yeah", "okay", "ok", "please", "and", "also", "then", "the", "a", "my", "it",
         "he", "she", "they", "i", "we", "you", "this", "that", "these", "those", "any", "all", "which", "where", "undo",
         "approve", "reject", "bill", "charge", "put", "take", "see", "look", "read", "write", "re-slice", "reslice"}
# how likely each verb is before the sound is looked at: "slice <name>'s order" is what he says most
PRIOR = {"slice": 40, "send": 10, "quote": 10, "confirm": 8}
TAIL = {"in", "the", "on", "and", "a", "to"}
FILLER = {"uh", "um", "er", "hey", "yes", "yeah", "okay", "ok", "and", "then", "so", "now", "please", "batsy"}
AMOUNT = r"(?:rs\.?\s*|₹\s*)?(?:\d[\d,]*(?:\.\d+)?|(?:a |one |two |three |four |five |six |seven |eight |nine )?(?:hundred|thousand)(?: (?:and )?(?:fifty|twenty|ten|five))?|(?:one|two|three|four|five|six|seven|eight|nine|ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?: (?:hundred|thousand))?(?:[- ](?:one|two|three|four|five|six|seven|eight|nine))?)"
INVOICE = r"(?:invoices?|in ?voices?|re ?voices?|envoys?|invoys?|invoke|bill)"
THING = r"(?:order|file|model|print|footprint|sprint|plate|job|part|stl|3mf)"


def _customers() -> set[str]:
    """First names of the customers (lower case), the way context_words matches them."""
    try:
        from batsy import context_words

        return {n.split()[0].lower() for n in context_words._company_names() if n and len(n.split()[0]) >= 4}
    except Exception:
        return set()


def _frames(cust: str) -> list[tuple[str, set[str]]]:
    c = rf"(?:{cust})(?:'s|s)?(?: das)?"
    return [
        # "<verb> Henrita for 300": nothing but a quote has this shape
        (rf"^(?P<v>.+?)\s+{c}\s+(?:for|at|to|is)\s+(?:rs\.?\s*|₹\s*)?{AMOUNT}\b", {"quote"}),
        (rf"^(?P<v>.+?)\s+{c}\s+(?:price|quote)\s+(?:to|at|as|for)\s+{AMOUNT}\b", {"quote"}),
        # "<verb> Henrita's invoice ..." / "<verb> the invoice to Henrita"
        (rf"^(?P<v>.+?)\s+(?:{c}\s+(?:(?:is|as|an?|the) )*{INVOICE}|(?:the |an? )?{INVOICE}\s+(?:to|for)\s+{c})\b", {"send", "make", "build"}),
        # "<verb> (in|the) Henrita's order"
        (rf"^(?P<v>.+?)\s+(?:(?:in|the|on) )?{c}\s+{THING}\b", {"slice", "confirm", "deliver"}),
    ]


def _sound(a: str) -> str:
    from batsy.voice.topics import sound_key

    return sound_key(a).replace(" ", "")


def _best(heard: str, allowed: set[str]) -> str:
    from rapidfuzz import fuzz

    h = _sound(heard)
    return max(sorted(allowed), key=lambda v: fuzz.ratio(h, _sound(v)) + PRIOR.get(v, 0))


def _verb_slot(text: str, allowed: set[str], m: re.Match) -> tuple[int, int, str] | None:
    """The span of the verb in `text` (start, end, original words) when it is NOT already a command."""
    v = m.group("v")
    start, end = m.start("v"), m.end("v")
    words = v.split()
    while words and words[0].lower().strip(",.") in FILLER:  # "Uh send ...", "Yes, send ..."
        skip = len(words[0]) + 1
        start += skip
        words = words[1:]
    if not words or len(words) > 2:
        return None
    bare = [w.lower().strip(",.?!") for w in words]
    while bare and bare[-1] in TAIL:  # "slides in", "pop and": the verb plus a little word the microphone added
        bare.pop()
    if not bare or any(b in KNOWN for b in bare):
        return None  # already a command (or a question word): leave it
    return start, end, " ".join(bare)


# --- slots: what KIND of thing the word is ------------------------------------------------------------------------------
# "a bannet order", "the file for benet", "send Karina's invoice": the word beside order / invoice / quote / file / model is a
# CUSTOMER, so it can only be one: it is matched against the customers (open orders first, the one just talked about first
# of all), never against the phone's contacts or anyone else. That is how "bannet" is Bennett and not Janet.
_focus: dict = {"name": "", "t": 0.0}
SLOT_NOUN = r"(?:orders?|invoices?|quotes?|files?|models?|prints?|jobs?|parts?|plates?|footprints?)"
SLOTS = [
    rf"\b(?:for|to|of|from)\s+(?:an?\s+|the\s+)?(?P<w>[a-z][a-z']{{2,}})(?:'s)?\s+{SLOT_NOUN}\b",   # for a bannet order
    rf"\b(?:an?\s+|the\s+)?(?P<w>[a-z][a-z']{{2,}})(?:'s)?\s+{SLOT_NOUN}\b",                         # bannet order
    rf"\b{SLOT_NOUN}\s+(?:for|of|to|from)\s+(?P<w>[a-z][a-z']{{2,}})\b",                              # invoice for bannet
]
NOT_A_NAME = {"the", "a", "an", "my", "our", "this", "that", "new", "last", "next", "old", "internal", "customer", "open",
              "first", "second", "third", "same", "other", "each", "every", "any", "all", "some", "his", "her", "their", "your",
              "its", "one", "two", "three", "whole", "full", "final", "current", "previous", "latest", "recent", "pending",
              "sliced", "printed", "ready", "done", "stl", "file", "order", "invoice", "quote", "send", "slice", "sent", "get",
              "make", "pull", "up", "me", "it", "them", "him", "her", "us", "you", "i", "we", "what", "which", "whose"}


def _customer_pool() -> list[tuple[str, int]]:
    """(first name, weight): customers with an open order weigh more, the one just discussed weighs most."""
    try:
        from batsy.shop import db

        rows = db.q("SELECT c.name, (SELECT COUNT(*) FROM orders o WHERE o.customer_id = c.id AND o.status NOT IN "
                    "('delivered','cancelled')) AS open FROM customers c WHERE c.name IS NOT NULL")
    except Exception:
        return []
    pool = {}
    for r in rows:
        first = r["name"].split()[0] if r["name"].split() else ""
        if len(first) < 3:
            continue
        w = 6 if r["open"] else 0
        if _focus["name"] == first.lower() and time.time() - _focus["t"] < 1800:
            w += 10
        pool[first] = max(pool.get(first, 0), w)
    return list(pool.items())


def resolve_slots(text: str) -> str:
    """Fix a customer name that sits in a customer slot. Never touches a word that already is a customer or an everyday word."""
    from rapidfuzz import fuzz

    pool = _customer_pool()
    if not pool:
        return text
    known = {n.lower() for n, _ in pool}
    low = text.lower()
    out, done = text, set()
    for rx in SLOTS:
        for m in re.finditer(rx, low):
            word = m.group("w")
            if word in known or word in NOT_A_NAME or word in done or word.endswith("'s") and word[:-2] in known:
                continue
            done.add(word)
            key = _sound(word)
            scored = sorted(((fuzz.ratio(key, _sound(n)) + w, n) for n, w in pool), reverse=True)
            best = scored[0]
            gap = best[0] - (scored[1][0] if len(scored) > 1 else 0)
            raw = best[0] - dict(pool)[best[1]]  # the sound alone
            from batsy import context_words

            everyday = word in context_words._dictionary()
            if raw >= (82 if everyday else 62) and gap >= 6:
                out = re.sub(rf"(?i)\b{re.escape(word)}\b", best[1], out, count=1)
                _write(text, out, "slot")
    return out


def remember(text: str) -> None:
    """The customer just spoken about is the one "that order" will mean for the next half hour."""
    low = text.lower()
    for n, _ in _customer_pool():
        if re.search(rf"\b{re.escape(n.lower())}\b", low):
            _focus.update(name=n.lower(), t=time.time())
            return


def repair(text: str) -> str:
    """Put the one verb the sentence shape allows in the verb slot. Unchanged when no customer is in the sentence."""
    if not text or len(text.split()) < 3:
        return text
    cust = _customers()
    out = text
    try:
        out = resolve_slots(out)
    except Exception as e:
        log.debug("slots: %s", e)
    text = out if out != text else text
    if cust:
        pat = "|".join(sorted(map(re.escape, cust), key=len, reverse=True))
        low = text.lower()
        for rx, allowed in _frames(pat):
            m = re.match(rx, low)
            if not m:
                continue
            slot = _verb_slot(low, allowed, m)
            if slot is None:
                break
            s, e, heard = slot
            verb = _best(heard, allowed)
            word = verb.capitalize() if text[s:s + 1].isupper() else verb
            out = text[:s] + word + text[e:]
            break
    out = _apply_confusions(out)
    remember(out)
    if out != text:
        _write(text, out, "frame")
        log.info("understood: %s  ->  %s", text, out)
    return out


# --- confusions: the same thing said twice --------------------------------------------------------------------------
_prev: dict = {"t": 0.0, "words": []}


def _table() -> dict:
    try:
        return json.loads(CONFUSIONS.read_text())
    except (OSError, ValueError):
        return {}


def _apply_confusions(text: str) -> str:
    t = _table()
    done = {k: v["to"] for k, v in t.items() if v.get("n", 0) >= 2}
    if not done:
        return text
    return " ".join(done.get(re.sub(r"[^\w']", "", w.lower()), w) for w in text.split())


def _vocab() -> set[str]:
    try:
        from batsy import context_words

        names = {w.lower() for n in context_words.names() for w in n.split()}
    except Exception:
        names = set()
    return names | {"quote", "slice", "send", "confirm", "deliver", "invoice", "group", "order", "print", "reprint"}


def note(text: str) -> None:
    """Called with each heard sentence. A near-identical sentence within 90 s whose only difference is one word that is a
    command or a name teaches the pair (a repeat means the first one was misheard)."""
    from difflib import SequenceMatcher

    from rapidfuzz import fuzz

    words = text.split()
    now = time.time()
    prev, ptime = _prev["words"], _prev["t"]
    _prev.update(t=now, words=words)
    if not prev or now - ptime > 90 or len(words) < 3 or abs(len(words) - len(prev)) > 0:
        return
    ops = [o for o in SequenceMatcher(None, [w.lower().strip(".,?!") for w in prev],
                                      [w.lower().strip(".,?!") for w in words]).get_opcodes() if o[0] != "equal"]
    if len(ops) != 1 or ops[0][0] != "replace" or ops[0][2] - ops[0][1] != 1:
        return
    a, b = prev[ops[0][1]].lower().strip(".,?!"), words[ops[0][3]].lower().strip(".,?!")
    if a == b or b not in _vocab() or a in _vocab() or fuzz.ratio(_sound(a), _sound(b)) < 35:
        return
    t = _table()
    e = t.setdefault(a, {"to": b, "n": 0})
    if e["to"] != b:
        e.update(to=b, n=0)
    e["n"] += 1
    CONFUSIONS.write_text(json.dumps(t, indent=1))
    log.info("understood: heard %r then %r: seen %d time(s)", a, b, e["n"])


def _write(raw: str, fixed: str, stage: str) -> None:
    try:
        with open(LOG, "a") as f:
            f.write(json.dumps({"t": round(time.time()), "in": raw, "out": fixed, "stage": stage}) + "\n")
    except OSError:
        pass


def report(days: float = 7) -> str:
    """`batsy heard`: what was changed lately, and the most common mishearings."""
    from collections import Counter

    rows = []
    try:
        for line in LOG.read_text().splitlines():
            r = json.loads(line)
            if time.time() - r["t"] < days * 86400:
                rows.append(r)
    except (OSError, ValueError):
        pass
    if not rows:
        return "Nothing has been corrected yet."
    pairs = Counter()
    for r in rows:
        a, b = r["in"].split(), r["out"].split()
        for x, y in zip(a, b):
            if x.lower() != y.lower():
                pairs[(x.strip(".,?!"), y.strip(".,?!"))] += 1
    top = ", ".join(f"{x} -> {y} ({n})" for (x, y), n in pairs.most_common(8))
    return f"{len(rows)} sentences corrected in {days:g} days. Most common: {top}."
