"""The company by voice (besides the admin page / PrintDesk Pro):

  "add the flute to the company"            a company order for that model, priced with your formula (a suggestion)
  "the flute print failed" / "...was a loss" the last print of it goes on the books as a loss (filament + machine time)
  "what's the quote for the flute"          the suggested price, and how it was worked out

The model is found the way slicing finds it: by name ("the flute" -> SingleFlute_F_Sharp_MAJOR) or who sent it.
"""
import json
import logging
import re
import time
from pathlib import Path
from batsy.config import DATA_DIR

INBOX_ROOT = Path.home() / "Batsy" / "inbox"
log = logging.getLogger("batsy.shop")
COMPANY = r"(?:the |my |our )?(?:[a-z]+ )?(?:company|companies|business|shop|kada company)"
ADD = re.compile(rf"\b(?:add|ads|put|move|make)\b (?P<what>.+?) (?:to|into|under|for|in|as) {COMPANY}(?: order| job)?\b|"
                 rf"\b(?P<what2>.+?) (?:is|was) (?:for|a job for|an order for) {COMPANY}\b")
FAILED = re.compile(r"\b(?:the )?(?P<what>.+?) print (?:failed|was a loss|broke|spaghettied|came off|got knocked)\b|"
                    r"\b(?:record|log|mark) (?:the )?(?P<what2>.+?)(?: print)? as (?:a )?(?:failed|loss)\b")
QUOTE = re.compile(r"\b(?:what(?:'?s| is)|how much is|give me) (?:the )?(?:quote|price) (?:for|of) (?:the )?(?P<what>.+)$")
HEARD = {"flew": "flute", "flu": "flute", "flutes": "flute", "floot": "flute"}  # how the mic hears it


def _model(app, what: str) -> Path | None:
    from batsy import slicer

    what = " ".join(HEARD.get(w, w) for w in what.split())
    if what in ("it", "this", "that", "the last one", "this one"):
        last = getattr(app, "slice_last", None) or {}
        m = Path(last["model"]) if last.get("model") else None
    else:
        m = slicer.resolve_model(f"slice {what}")
    if m is None:
        return None
    orig = m.with_name(re.sub(r" (?:laid|turned)$", "", m.stem) + m.suffix)  # the file as sent, not a turned copy
    return orig if orig.exists() else m


def _order_for(model: Path) -> dict | None:
    from batsy.shop import db

    name = re.sub(r" (?:laid|turned)$", "", model.stem).replace("_", " ")
    return db.one("SELECT * FROM orders WHERE title = ? AND status != 'cancelled' ORDER BY id DESC LIMIT 1", (name,)) \
        or db.one("SELECT * FROM orders WHERE notes LIKE ? AND status != 'cancelled' ORDER BY id DESC LIMIT 1",
                  (f"%Plate: {model.stem}%",))  # a set of parts on one plate: found by its plate's name


SET = re.compile(r"^(?:the |that |this |my )?(?:latest|last|current|new|newest)? ?(?:slice|plate|sliced plate|set|print|"
                 r"printing one|one printing)$|^what(?:'s| is) (?:printing|on the printer)(?: now)?$|"
                 r"^(?:what|everything|all|the (?:files?|parts?|things?)) (?:[a-z]+) (?:just )?(?:sent|said|send|shared)$|"
                 r"^(?:his|her|their|those|these|the) (?:parts|files|set|plate)$|^it$|^this$|^that$")


def add_set(app, what: str, who: str = "Jonathan") -> str | None:
    """"add the latest slice / what Rehaan sent to the company": one order with every part and how many (it added
    just the newest of Rehaan's three files, or couldn't find a model called "latest slice")."""
    from collections import Counter

    from batsy import printagent
    from batsy.shop import jobs, quote

    st = {}
    if "print" in what:  # "the latest print": what's on the printer now, not the last slice
        try:
            st = json.loads((DATA_DIR / "print_status.json").read_text())
        except (OSError, ValueError):
            st = {}
    if st.get("gcode") and st.get("state") in ("printing", "paused", "starting"):
        gcode = Path(st["gcode"])
        parts = [_model_named(n) for n in re.sub(r" (?:laid|turned|arranged)$", "", gcode.stem.rsplit(" - ", 1)[0]).split(" + ")]
        if not all(parts):
            return None
    else:
        st = {}
        last = printagent.recall() or {}
        parts = [Path(x) for x in [last.get("model"), *(last.get("others") or [])] if x]
        if not parts or not all(p.exists() for p in parts):
            return None
        gcode = Path((last.get("gcode") or (last.get("result") or {}).get("gcode") or ""))
    stem = gcode.stem.rsplit(" - ", 1)[0] if gcode.name else " + ".join(p.stem for p in parts)
    counts = Counter(parts)
    sender = parts[0].parent.name if parts[0].parent.name not in ("Jonathan", "") else ""
    nice = lambda p: re.sub(r" (?:laid|turned)$", "", p.stem).replace("_", " ")  # (not "Clamp Body turned")
    if len(counts) == 1 and len(parts) == 1:  # one part: just its name ("Ratchet Bridge")
        title = nice(parts[0])
    else:
        title = (f"{sender}'s set" if sender else "Set") + ": " + ", ".join(f"{n}× {nice(p)}" for p, n in counts.items())
    o = jobs.create_order(who, customer={"name": sender} if sender else None, title=title[:120],
                          notes=f"Plate: {stem}")
    for p, n in counts.items():
        quote.add_part(o["id"], p.name, src=p, qty=n)
    log.info("company: %s added as %s", title, o["code"])
    tracked = ""
    if st:  # it's printing now: tracked from here, so its finish logs the cost and the profit
        from batsy.shop import db

        if not db.one("SELECT id FROM runs WHERE outcome = 'printing'"):
            db.insert("runs", order_id=o["id"], job_id=None, plate_copies=1, gcode=str(gcode),
                      started=st.get("started") or time.time(), outcome="printing", reason=None)
            tracked = " I'm tracking the print that's running, so I'll log the profit when it finishes."
    return (f"Added {title} to the company as order {o['code']}.{tracked} "
            f"I'll work out a suggested price; say quote it at a price to set yours.")


def _model_named(stem: str) -> Path | None:
    """"Ratchet_Bridge" -> the newest model file with that name in the inbox."""
    hits = sorted((p for ext in ("stl", "3mf", "obj", "step", "stp") for p in INBOX_ROOT.rglob(f"{stem}.{ext}")
                   if "sliced" not in p.parts), key=lambda p: p.stat().st_mtime, reverse=True)
    return hits[0] if hits else None


def add(app, model: Path, who: str = "Jonathan") -> str:
    from batsy.shop import jobs, quote

    name = re.sub(r" (?:laid|turned)$", "", model.stem).replace("_", " ")
    existing = _order_for(model)
    if existing:
        return f"{name} is already in the company as order {existing['code']}."
    sender = model.parent.name if model.parent.name not in ("Jonathan", "") else ""
    o = jobs.create_order(who, customer={"name": sender} if sender else None, title=name,
                          notes=f"From {sender or 'you'}: {model.name}")
    quote.add_part(o["id"], model.name, src=model)
    log.info("company: %s added as %s", name, o["code"])
    return o["code"]


def record_failure(app, model: Path, reason: str = "") -> str | None:
    """The newest print of that model, on the books as a failed run (everything it used is a loss)."""
    from batsy import slicer
    from batsy.config import DATA_DIR
    from batsy.shop import costing, db

    stem = re.sub(r" (?:laid|turned)$", "", model.stem)
    try:
        hist = json.loads((DATA_DIR / "prints" / "history.json").read_text())
    except (OSError, ValueError):
        hist = []
    pick = next((h for h in reversed(hist) if Path(h["gcode"]).stem.startswith(stem)), None)
    if not pick:
        return None
    o = _order_for(model)
    if db.one("SELECT id FROM runs WHERE gcode = ? AND outcome = 'failed'", (pick["gcode"],)):
        return "already"
    est = slicer._estimates(Path(pick["gcode"])) if Path(pick["gcode"]).exists() else {}
    grams, hours = float(est.get("grams") or 0), slicer.hours(est.get("time") or "")
    c = costing.run_cost(grams, hours)
    db.insert("runs", order_id=o["id"] if o else None, gcode=pick["gcode"], started=pick["t"],
              ended=pick["t"] + hours * 3600, outcome="failed", progress=100, grams=grams, hours=hours,
              cost=c["total"], loss=c["total"], breakdown=json.dumps(c), reason=reason or "failed", stopped_by="Jonathan")
    db.event("Jonathan", "run", f"Failed print of {stem.replace('_', ' ')}: ₹{c['total']:.0f} lost", f"order:{o['id']}" if o else "")
    return f"₹{c['total']:.0f}"


def adopt_print(gcode: Path, keep: Path, started: float) -> None:
    """A print started with "print it" / the phone's Print button, of a part that's in a company order: tracked like
    a queue print, so a stop, a failure or a finish goes on the books with the laptop's real time and filament
    (stopped half way: the grams up to that line and the hours it ran, all a loss)."""
    from batsy.shop import db

    if db.one("SELECT id FROM runs WHERE outcome = 'printing'"):
        return  # the company queue started this one itself
    stem = re.sub(r" (?:laid|turned)$", "", gcode.stem.rsplit(" - ", 1)[0])
    o = _order_for(Path(stem + ".stl"))
    if not o:
        return
    db.insert("runs", order_id=o["id"], job_id=None, plate_copies=1, gcode=str(keep), started=started,
              outcome="printing", reason=None)
    db.event("batsy", "run_started", f"Printing {o['code']} {o['title']}", f"order:{o['id']}")
    log.info("company: tracking the print of %s (%s)", o["title"], o["code"])


def suggested(model: Path) -> str:
    from batsy.shop import quote

    o = _order_for(model)
    if not o:
        return ""
    pr = quote.reprice(o["id"])
    if not pr or not pr.get("price"):
        return f"I'm still working out {o['title']}'s numbers; ask me again in a minute."
    line = (pr.get("lines") or [{}])[0]
    return (f"Suggested price for {o['title']}: ₹{pr['price']:.0f}, from {line.get('grams', 0):.0f} grams and "
            f"{line.get('hours', 0):.1f} hours at {pr.get('formula', 'your rates')}. The final price is yours.")


# "quote the Deepak probe at 350 rupees" (heard "a port Deepak probe at...": it chatted about it and saved nothing)
SET_PRICE = re.compile(r"^(?:a |the |so |ok |okay |um |uh )*(?:set (?:the )?)?(?:quote|price|charge|sell|port|court|coat|"
                       r"quoted|cote)(?: (?:for|of))? (?:the )?(?P<what>.+?) (?:at|for|to|as) (?:rs\.? |rupees |₹)?"
                       r"(?P<amt>\d[\d,]*(?: \d{2,3})?(?: (?:rupees|rs|bucks|inr))?|[a-z ,]+? (?:rupees|rs|bucks|inr))$"
                       r"|^(?:charge|price) (?:rs\.? |₹)?(?P<amt2>\d[\d,]*) (?:rupees )?for (?:the )?(?P<what2>.+)$")


UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}


def _amount(text: str) -> int | None:
    """₹ from what was said: "350", "three fifty", "three hundred and fifty", "uh three c three fifty" (a stumble:
    the last clean number wins), "one thousand two hundred"."""
    t = re.sub(r"\b(?:rupees|rs|bucks|inr|and|uh|um)\b", " ", text.lower().replace(",", ""))
    digits = re.findall(r"\d+", t)
    if digits:
        return int("".join(digits[-2:])) if len(digits) >= 2 and len(digits[-1]) == 2 else int(digits[-1])
    words = [w for w in t.split() if w in UNITS or w in TENS or w in ("hundred", "thousand")]
    if "hundred" in words or "thousand" in words:
        total, cur = 0, 0
        for w in words:
            if w == "thousand":
                total, cur = total + (cur or 1) * 1000, 0
            elif w == "hundred":
                cur = (cur or 1) * 100
            else:
                cur += UNITS.get(w, TENS.get(w, 0))
        return total + cur or None
    # "three fifty" = 350: the last unit before a tens word, or two small numbers in a row
    nums = [UNITS.get(w, TENS.get(w)) for w in words]
    if len(nums) >= 2 and nums[-1] >= 10 and nums[-2] < 10:
        return nums[-2] * 100 + nums[-1]
    return nums[-1] if nums else None


RENAME = re.compile(r"^(?:i |please |can you |could you |ok |okay |so )*(?:rename|re name|call|name) (?:the |my |that |this )?"
                    r"(?:latest |last |current |new )?(?:print|sprint|order|set|slice|job|plate|one)(?: (?:as|to|it))? "
                    r"(?P<new>[a-z0-9][a-z0-9 '-]{0,40})$")


def rename(app, n: str) -> str | None:
    """"rename the latest print to Adlin" (heard "sprint"): the order being printed, else the newest order."""
    from batsy.shop import db, jobs

    m = RENAME.match(n)
    if not m:
        return None
    o = db.one("SELECT o.* FROM orders o JOIN runs r ON r.order_id = o.id WHERE r.outcome = 'printing' "
               "ORDER BY r.id DESC LIMIT 1") or db.one("SELECT * FROM orders WHERE status != 'cancelled' "
                                                       "ORDER BY id DESC LIMIT 1")
    if not o:
        return "There's no order to rename yet."
    new = " ".join(w if w.isdigit() else w.capitalize() for w in m["new"].split())
    jobs.edit_order(o["id"], "Jonathan", title=new, notes=((o.get("notes") or "") + f"\nWas: {o['title']}").strip())
    log.info("company: %s renamed %r -> %r", o["code"], o["title"], new)
    return f"Renamed order {o['code']} to {new}. It was {o['title']}."


def set_price(app, n: str) -> str | None:
    m = SET_PRICE.match(n)
    if not m:
        return None
    what = (m.group("what") or m.group("what2") or "").strip()
    amt = _amount(m.group("amt") or m.group("amt2") or "")
    if not amt:
        return None
    model = _model(app, re.sub(r"^(?:the|this|that|my) ", "", what))
    if model is None:
        return f"I can't find a model called {what}."
    from batsy.shop import jobs

    o = _order_for(model)
    if not o:
        add(app, model)
        o = _order_for(model)
    if not o:
        return f"I couldn't add {model.stem} to the company."
    jobs.edit_order(o["id"], "Jonathan", price_override=amt)
    return f"Quoted {model.stem.replace('_', ' ')} at ₹{amt} (order {o['code']})."


DELIVERED = [re.compile(p) for p in (
    r"^(?:i |we )?(?:just |already |have )*(?:delivered|handed over|dropped off|gave|gave them|passed on)(?: it| them| the)? (?P<what>.+)$",
    r"^(?P<what>.+?) (?:was|were|got|has been|have been|is|are) (?:delivered|handed over|dropped off|given|picked up|collected)"
    r"(?: to (?P<who>.+))?$",
    r"^(?:mark|log|record|put) (?P<what>.+?) as (?:delivered|done|handed over)$")]
_pending: dict = {"ids": [], "t": 0.0}
ALL = re.compile(r"\b(?:everything|all of (?:it|them)|all|both|the lot|them all)\b")


def _tidy(t: str) -> str:
    return re.sub(r"\b(?:turned|laid|print|order|the|a|my|his|her|set|parts?|stuff|that|this)\b|['’]s|\d+×|[^\w ]", " ", t.lower()).strip()


def _ready() -> list[dict]:
    from batsy.shop import db

    return db.q("SELECT o.id, o.code, o.title, o.status, o.price, o.price_override, o.paid, c.name AS cust FROM orders o "
                "LEFT JOIN customers c ON c.id = o.customer_id WHERE o.status IN ('ready') ORDER BY o.id")


def _key(text: str, cust: str = "") -> str:
    """An order's title or what you said, without filler and without the customer's name (it's in Rehaan's every
    title: "rehaan's order" must not pick the clamps over the wedge)."""
    t = _tidy(text)
    return re.sub(rf"\b{re.escape(cust.lower().split()[0])}\b", " ", t).strip() if cust else t


def deliver(app, n: str) -> str | None:
    """"Adlin print was delivered" / "I delivered Rehaan's order": the order is marked delivered (what's still owed is
    said). Several could be meant, or none matches: Batsy asks which (it used to answer "Logged the delivery" with
    nothing logged: the model made that up, and 3 orders stayed ready to deliver)."""
    from rapidfuzz import fuzz

    from batsy.shop import jobs

    pool, what, answer = _ready(), "", False
    if _pending["ids"] and time.time() - _pending["t"] < 180:  # the answer to "which one?"
        asked = [o for o in pool if o["id"] in _pending["ids"]]
        if asked and (ALL.search(n) or any((o["cust"] or "").lower().split()[0:1] == [w] for o in asked for w in re.findall(r"[a-z]+", n))
                      or any(len(_key(o["title"], o["cust"] or "")) > 2 and fuzz.token_set_ratio(_key(n), _key(o["title"], o["cust"] or "")) >= 70
                             for o in asked)):
            pool, what, answer = asked, n, True
    if not answer:
        m = next((r.match(n) for r in DELIVERED if r.match(n)), None)
        if not m or re.search(r"\b(?:message|email|mail|file|photo|package|parcel|food|pizza|order from)\b", n):
            return None
        what = f"{m['what']} {m.groupdict().get('who') or ''}".strip()
    if not pool:
        return "Nothing is waiting to be delivered."
    cust = [o for o in pool if o["cust"] and o["cust"].split()[0].lower() in what.lower()]
    said = _key(what, cust[0]["cust"] if cust else "")
    scored = sorted(((fuzz.token_set_ratio(said, _key(o["title"], o["cust"] or "")), o) for o in (cust or pool)
                     if said and _key(o["title"], o["cust"] or "")), key=lambda x: -x[0])
    pick = []
    if ALL.search(what) and not (cust and not ALL.search(what.replace("all", ""))):
        pick = cust or pool
    elif scored and scored[0][0] >= 80 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 10):
        pick = [scored[0][1]]  # a name that picks one ("the clamp bodies", "the locking wedge", "Deepak probe")
    elif cust and (len(cust) == 1 or not said or re.search(r"\b(?:order|orders|set|print|prints|things?|stuff|all)\b", what)):
        pick = cust  # a person ("Rehaan's order"): what's ready for them
    if not pick:
        names = "; ".join(f"{o['title'].replace(' turned', '')}" + (f" for {o['cust']}" if o["cust"] else "") for o in pool)
        _pending.update(ids=[o["id"] for o in pool], t=time.time())
        return f"Which one? Ready to deliver: {names}. Say its name, or all of them."
    _pending.update(ids=[], t=0.0)
    out = []
    for o in pick:
        jobs.edit_order(o["id"], "Jonathan", status="delivered")
        price = o["price_override"] if o["price_override"] is not None else o["price"]
        owed = max(0, (price or 0) - (o["paid"] or 0))
        out.append(f"{o['title'].replace(' turned', '')}" + (f" ({'₹%d still owed' % owed if owed else 'paid'})" if price else ""))
    left = len(_ready())
    log.info("company: delivered %s", "; ".join(o["code"] for o in pick))
    _price_q.update(ids=[o["id"] for o in pick], t=time.time())
    return (f"Marked as delivered: {'; '.join(out)}." + (f" {left} still ready to deliver." if left else " Nothing else is waiting.")
            + " " + _price_question())


_price_q: dict = {"ids": [], "t": 0.0}


def _price_question() -> str:
    from batsy.shop import jobs

    o = jobs.order(_price_q["ids"][0]) if _price_q["ids"] else None
    if not o:
        return ""
    price = o["price_override"] if o.get("price_override") is not None else o.get("price")
    return (f"What price did you deliver {o['title'].replace(' turned', '')} at?"
            + (f" It was quoted ₹{round(price)}; say the amount, or 'as quoted'." if price else " Say the amount."))


def price_reply(app, n: str) -> str | None:
    """The answer to "what price did you deliver it at?": an amount, or "as quoted" / "same"."""
    if not _price_q["ids"] or time.time() - _price_q["t"] > 300:
        return None
    from batsy.shop import jobs

    oid = _price_q["ids"][0]
    quoted = re.search(r"\b(?:as quoted|same|quoted|that'?s right|correct|yes|yeah|no change|unchanged)\b", n)
    skip = re.search(r"\b(?:skip|never ?mind|forget it|leave it|no)\b", n) and not quoted
    amt = None if quoted or skip else _amount(n)
    if not (quoted or skip or amt):
        return None
    o = jobs.order(oid)
    msg = ""
    if amt:
        jobs.edit_order(oid, "Jonathan", price_override=amt)
        owed = max(0, amt - (o["paid"] or 0)) if o else amt
        msg = f"Recorded {o['title'].replace(' turned', '') if o else 'it'} at ₹{round(amt)}" + (f", ₹{round(owed)} still owed." if owed else ", paid.")
    elif quoted:
        msg = "Kept the quoted price."
    _price_q["ids"] = _price_q["ids"][1:]
    return (msg + " " + _price_question()).strip()


def handle(app, n: str) -> str | None:
    said = price_reply(app, n) or rename(app, n) or set_price(app, n) or deliver(app, n)
    if said:
        return said
    m = ADD.search(n)
    if m and SET.match((m.group("what") or m.group("what2") or "").strip()):
        said = add_set(app, (m.group("what") or m.group("what2") or "").strip())
        if said:
            return said
    if m:
        what = (m.group("what") or m.group("what2") or "").strip()
        what = re.sub(r"^(?:the|this|that|my) ", "", what) if what not in ("it", "this", "that") else what
        model = _model(app, what)
        if model is None:
            return f"I can't find a model called {what}. Send it to me first, or say its name again."
        code = add(app, model)
        if " " in code:  # already there
            return code
        lost = record_failure(app, model, "it failed earlier") if re.search(r"\b(?:fail|loss|lost)", n) else None
        name = model.stem.replace("_", " ")
        return (f"Added {name} to the company as order {code}." + (f" The failed print is on the books as a {lost} loss."
                                                                   if lost and lost != "already" else "")
                + " I'll work out a suggested price from its slice.")
    m = FAILED.search(n)
    if m:
        what = (m.group("what") or m.group("what2") or "").strip()
        model = _model(app, re.sub(r"^(?:the|this|that|my) ", "", what))
        if model is None:
            return None
        lost = record_failure(app, model, "failed print")
        if lost is None:
            return f"I haven't printed {model.stem.replace('_', ' ')} yet."
        if lost == "already":
            return "That failed print is already on the books."
        return f"Recorded: the failed {model.stem.replace('_', ' ')} print cost {lost}, all of it a loss."
    m = QUOTE.search(n)
    if m:
        model = _model(app, re.sub(r"^(?:the|this|that|my) ", "", m.group("what").strip()))
        return (suggested(model) or None) if model else None
    return None


def print_finished(app, gcode: str, job: str, grams: float, hours: float) -> str | None:
    """A print finished: a company order's run is logged with what it cost, the order is ready to deliver, and the
    profit is said ("Deepak probe is done" was never logged: no cost, no profit). None if it isn't a company print."""
    from batsy.shop import costing, db

    stem = re.sub(r" (?:laid|turned|arranged)$", "", Path(gcode).stem.rsplit(" - ", 1)[0]) if gcode else job.split(" · ")[0]
    o = _order_for(Path(stem + ".stl")) or _order_for(Path(job.split(" · ")[0] + ".stl"))
    if not o:
        return None
    c = costing.run_cost(grams, hours)
    # the shop's watcher (jobs.check) may have closed this run already: the same run, never a second one
    run = db.one("SELECT id FROM runs WHERE order_id = ? AND (outcome = 'printing' OR (outcome = 'done' AND ended > ?)) "
                 "ORDER BY id DESC LIMIT 1", (o["id"], time.time() - 3600))
    vals = dict(ended=time.time(), outcome="done", progress=100, grams=grams, hours=hours, cost=c["total"],
                breakdown=json.dumps(c))
    if run:
        db.update("runs", run["id"], **vals)
    else:
        db.insert("runs", order_id=o["id"], job_id=None, plate_copies=1, gcode=gcode, started=time.time() - hours * 3600,
                  reason=None, **vals)
    db.update("orders", o["id"], status="ready", updated=time.time())
    db.event("batsy", "run_done", f"{o['code']} {o['title']} printed", f"order:{o['id']}")
    price = o["price_override"] if o.get("price_override") is not None else o.get("price")
    name = o["title"]
    if price:
        return (f"{name} is printed and ready to deliver: it cost ₹{c['total']:.0f} to print, quoted at ₹{price:.0f}, "
                f"so ₹{price - c['total']:.0f} profit.")
    return f"{name} is printed and ready to deliver. It cost ₹{c['total']:.0f} to print; it has no price yet."
