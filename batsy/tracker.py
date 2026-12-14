"""Things you're doing that Batsy keeps track of: a hackathon, a course, an application, a competition.

  "batsy keep track, I'm doing the scaler hackathon"   (or "track the …", "I'm doing the …, keep track of it")

  1. its emails, from every inbox: the ones whose sender / subject / text name it
  2. its dates: read out of those emails first; if they don't give a deadline, Claude reads the event's own page
     (from the emails' links) and the web, once, and says the timeline
  3. each date under the clock on its day, a reminder the evening before
  4. its GitHub repo: watched for (a new repo whose name or description matches), then the last push and today's
     commits
  5. new mail about it is always "important" and refreshes the timeline
  6. "how's the hackathon going", "what's left for it", "stop tracking it"; and a Tracking panel in the cockpit
Kept in tracking.json.
"""
import datetime as dt
import json
import logging
import re
import threading
import time
import urllib.request
from pathlib import Path

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.tracker")
FILE = DATA_DIR / "tracking.json"
GITHUB_USER = "jonathanvineet"
_lock = threading.RLock()
START = re.compile(r"\b(?:keep (?:a )?track|track|follow|watch)(?: of)?(?: that)?(?:,)? (?:i'?m |i am )?(?:doing |participating in |"
                   r"taking part in |working on |in |on |over |for |taking )?(?:the |a |my )?(?P<name>.+?)(?: for me)?$|"
                   r"\bi'?m (?:doing|participating in|taking part in|in|taking) (?:the |a )?(?P<name2>.+?)[,.]? "
                   r"(?:so )?(?:keep track|track it|keep (?:an )?eye)")
HEARD = {"scalar": "scaler", "whisper": "wispr", "wisper": "wispr", "wisprflow": "wispr", "whisperflow": "wispr"}
STOP = {"the", "and", "with", "from", "for", "about", "this", "that", "doing", "something", "similar", "keep", "track",
        "hackathons", "event", "thing", "program", "programme", "batsy", "also"}


BUILD = re.compile(r"hackathon|\bhack\b|\bfest\b|\bjam\b|buildathon|codeathon|datathon|competition|contest|challenge|developer|"
                   r"devpost|open ?source|\bctf\b|\bcup\b|startup|demo day", re.I)


def wants_repo(t: dict) -> bool:
    """Only something you BUILD gets a GitHub question (a hackathon, a competition): a college application, a course,
    an exam or an appointment never does ("it asked for GitHub for the Centrale Nantes application")."""
    return bool(BUILD.search(f"{t.get('name', '')} {t.get('summary', '')}")) or bool(t.get("repo"))


def _load() -> list[dict]:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return []


def _save(items: list[dict]) -> None:
    FILE.write_text(json.dumps(items, indent=1))


def active() -> list[dict]:
    return [t for t in _load() if not t.get("stopped")]


# words every event's title has: alone they'd match half the inbox ("build", "developer", "day")
GENERIC = {"build", "before", "after", "day", "days", "developer", "developers", "dev", "fest", "festival", "challenge",
           "contest", "summit", "conference", "week", "online", "global", "edition", "season", "hack", "start", "here",
           "home", "welcome", "official", "register", "registration", "2025", "2026", "2027", "india", "world", "series"}
HOSTS = {"devpost", "github", "google", "notion", "lu", "luma", "unstop", "devfolio", "hackerearth", "eventbrite",
         "medium", "substack", "linktr", "forms", "docs", "sites", "vercel", "netlify", "framer", "wix", "typeform"}


def _keywords(name: str) -> list[str]:
    words = [HEARD.get(w, w) for w in re.findall(r"[a-z0-9]{3,}", name.lower())]
    return [w for w in dict.fromkeys(words) if w not in STOP]


INBOXES = {"mail.google.com", "gmail.com", "accounts.google.com", "accounts.spotify.com", "outlook.live.com", "outlook.office.com"}


def brand(url: str) -> str:
    """The name in a site's address: build.qorechain.io -> qorechain; deckthepixels.devpost.com -> deckthepixels."""
    host = re.sub(r"^www\.", "", re.sub(r"^https?://", "", url or "").split("/")[0].split(":")[0].lower())
    parts = [x for x in host.split(".") if x]
    if len(parts) < 2:
        return ""
    name = parts[-2] if parts[-2] not in ("co", "com", "ac", "org", "gov") or len(parts) < 3 else parts[-3]
    if name in HOSTS and len(parts) >= 3:  # a page on a shared host: the event's own subdomain
        name = parts[0]
    return "" if name in HOSTS or len(name) < 3 else name


def _page_name(title: str, url: str) -> str:
    """A short name from a page title: the part that has the site's name in it, not the slogan."""
    b = brand(url)
    pieces = [x.strip() for x in re.split(r"\s+[|·–—-]\s+|:\s+", title or "") if x.strip()]
    pick = next((x for x in pieces if b and b in x.lower().replace(" ", "")), pieces[0] if pieces else b or url)
    return re.sub(r"^(?:the|welcome to)\s+", "", pick, flags=re.I)


def match_mail(row) -> dict | None:
    """The tracked thing this email is about, if any (two of its words, or one rare one, in sender/subject/text)."""
    hay = f"{row['sender']} {row['subject']} {(row['body'] or '')[:3000]}".lower()
    for t in active():
        if t.get("kind") == "project":  # your own making: no emails about it
            continue
        if t.get("brand"):  # started from its website: its own name has to be there ("build" + "developer" isn't it)
            if t["brand"] in hay:
                return t
            continue
        hits = [k for k in t["keywords"] if k in hay]
        if len(hits) >= 2 or (len(t["keywords"]) == 1 and hits):  # two of its words: "Scaler" alone is their ads
            return t
    return None


# --- starting, and working out its timeline ------------------------------------------------------------------------------
def start_project(app, name: str, said: str) -> str:
    """A thing you're making: its steps and parts from what you said (the local AI), kept with a brain note; a
    wiring diagram from Claude when you asked for one. No emails, no web, no dates."""
    from batsy import browser

    name = re.sub(r"\s+", " ", name).strip(" .,").capitalize()
    with _lock:
        items = _load()
        same = next((t for t in items if not t.get("stopped") and t["name"].lower() == name.lower()), None)
    if same:
        return f"I'm already keeping track of {same['name']}."
    plan = {}
    try:
        plan = json.loads(browser._now(
            f"Jonathan is making: {name}. What he said: \"{said}\". Reply as JSON: {{\"steps\": [the jobs left to do, in "
            f"order, each starting with a verb, 3-7 words, like 'Print the 4 lithophane panes', 'Design the box', "
            f"'Wire the touch light'; a part on its own is never a step], \"parts\": [every part or material he "
            f"mentioned, short]}}. Only what he said.", 400, json_mode=True))
    except Exception as e:
        log.info("project plan: %s", e)
    parts = [str(x)[:60] for x in (plan.get("parts") or []) if str(x).strip()][:20]
    plain = {x.lower() for x in parts}
    steps = [{"what": str(x)[:80], "done": False} for x in (plan.get("steps") or [])
             if str(x).strip() and str(x).lower() not in plain and len(str(x).split()) >= 2][:10]  # (a part isn't a step)
    t = {"id": int(time.time()), "name": name, "kind": "project", "keywords": _keywords(name), "started": time.time(),
         "timeline": [], "repo": None, "summary": said[:600], "sources": [], "updated": time.time(),
         "steps": steps, "parts": parts}
    with _lock:
        items = _load()
        items.append(t)
        _save(items)
    _to_brain(t)
    wants = DIAGRAM.search(said)
    if wants:
        threading.Thread(target=_diagram, args=(app, t["id"], said), daemon=True).start()
    first = next((x["what"] for x in steps), "")
    return (f"Keeping track of {name}: {len(steps)} steps" + (f", starting with {first.lower()}" if first else "")
            + (f", and {len(parts)} parts" if parts else "") + "."
            + (" Claude is drawing the wiring diagram; it'll be in your brain note." if wants else ""))


def _diagram(app, tid: int, said: str) -> None:
    """The wiring for a project, from Claude, into its brain note (a parts table, the connections, a schematic in
    text, values worked out, and what to check before powering it)."""
    from batsy import claude_code

    t = next((x for x in _load() if x["id"] == tid), None)
    if not t:
        return
    md = claude_code.run(
        f"Jonathan is building {t['name']}. What he said: \"{said}\". Parts he has: {', '.join(t.get('parts', []))}. "
        "Write the wiring for it in Markdown, for a beginner holding the parts: a parts table (with the likely part "
        "and any value to check on it), every connection as a numbered list (pin to pin), a schematic drawn in a ```text "
        "block, resistor values worked out (show the sum), and a short 'check before powering it' list. Say what you "
        "assumed where a part wasn't specific. Reply with only that Markdown: no preamble, no closing note, and don't "
        "write or save any files (Batsy saves it).", f"wiring: {t['name'][:30]}", timeout=600, cfg=app.cfg,
        args=["--allowedTools", "WebSearch,WebFetch"])
    md = _tidy_wiring(md or "")
    if not md or claude_code.limited(md):
        app.announce(f"I couldn't draw the wiring for {t['name']} yet: {md or 'no answer'}")
        return
    with _lock:
        items = _load()
        for x in items:
            if x["id"] == tid:
                x["wiring"] = md
        _save(items)
    _to_brain(next(x for x in _load() if x["id"] == tid))
    app.announce(f"The wiring diagram for {t['name']} is in your brain note, under Projects, Tracking.")


def _tidy_wiring(md: str) -> str:
    """Claude's wiring, ready for the note: no title of its own (the note has one), no sign-off after a rule."""
    import re as _re

    md = _re.sub(r"\A\s*# [^\n]*\n+", "", md.strip())
    md = _re.split(r"\n-{3,}\s*\n(?=[^\n]*(?:couldn'?t|saved|memory|let me know|next time))", md)[0]
    return md.strip()


LINK_JUNK = re.compile(r"unsubscribe|track|click|utm_|mailto|accounts\.google|google\.com|//c\.gle/|//t\.co/|bit\.ly|lnkd\.in|"
                       r"list-manage|sendgrid|mailchimp|instagram\.com|facebook\.com|linkedin\.com|twitter\.com|youtube\.com")


def _from_email(app, page: dict) -> str | None:
    """"Keep track of this" on an open email: the email is only the pointer. Read what it is about, take the links in
    it (the programme's own pages), and track THAT, so its deadlines come from the pages the email points to."""
    from batsy import browser

    text = re.sub(r"\s+", " ", page.get("text") or "")[:6000]
    links = []
    for u in re.findall(r"https?://[^\s\"'<>\]\)]+", page.get("text") or ""):
        u = u.rstrip(".,;")
        if len(u) < 200 and u not in links and not LINK_JUNK.search(u):
            links.append(u)
    if re.search(r"(?i)\bmaster|\bmsc\b", text):  # a master's application: the master's pages first, not the bachelor's
        links.sort(key=lambda u: not re.search(r"(?i)master|msc", u))
    title = re.sub(r"\s+-\s+[^-]*@[^-]*-\s+Gmail$|\s+-\s+Gmail$", "", page.get("title") or "").strip()
    name = ""
    try:
        j = json.loads(browser._now(
            "This is an email Jonathan opened and asked Batsy to keep track of. What is the real thing behind it that has "
            "dates to follow (an application, a course, a delivery, an event)? Reply ONLY JSON: "
            '{"name": "short name, e.g. Centrale Nantes MSc application", "what": "one line"}.\n\n'
            f"SUBJECT: {title}\n\n{text[:3500]}", 200, json_mode=True))
        name = str(j.get("name") or "").strip()
    except Exception as e:
        log.debug("email name: %s", e)
    name = name or re.sub(r"(?i)\s*[-–]\s*(complete|confirmation|confirmed|received)\s*$", "", title)
    if not name or "@" in name:
        return None
    first = links[0] if links else ""
    out = start(app, name, page={"url": first or f"mail://{re.sub(r'[^a-z0-9]+', '-', name.lower())}", "title": name,
                                 "text": text, "links": links[1:5]})
    return out + (f" I'll read {len(links)} link{'s' if len(links) != 1 else ''} from the email for the dates." if links else "")


def start(app, name: str, page: dict | None = None) -> str:
    if page:  # from the browser extension: the page itself (its text helps find the dates without Claude)
        name = _page_name(page.get("title") or "", page.get("url") or "") or name
    elif re.fullmatch(r"(?:this|it|this one|this page|this site|this (?:hackathon|event|competition|course|program(?:me)?|"
                    r"contest|challenge))", name.strip(" .,")):
        from batsy import browser  # "keep track of this hackathon": the page you're on

        page = browser.current()
        if not page:
            return "Which one? I can't see a page open in the browser. Say its name."
    if page:
        name = _page_name(page.get("title") or "", page.get("url") or "")
    host = re.sub(r"^www\.", "", re.sub(r"^https?://", "", (page or {}).get("url") or "").split("/")[0].lower())
    if page and host in INBOXES and len(page.get("text") or "") > 300 and "mail.google" in host:
        said = _from_email(app, page)  # an open email: follow its links and track what it's really about
        if said:
            return said
    if "@" in name or host in INBOXES:  # an inbox or a login page is not an event: say so instead of tracking junk
        return ("That page is your inbox, not an event, so I haven't started tracking anything. Say the name of what "
                "to track, like: keep track of the Stellar hackathon. Or open the event's own page and say it there.")
    name = re.sub(r"(?i)\bcentral(?:e)? (?:lands?|nants?|nance|nontes|nonts|nance)\b", "Centrale Nantes", name)  # (heard)
    name = re.sub(r"(?i)^(?:on|over|about|for) (?:the )?", "", name.strip(" .,"))
    name = " ".join(HEARD.get(w, w) for w in name.strip(" .,").split())
    name = re.sub(r"\b(?:or something(?: similar)?|or so|and stuff)\b", "", name).strip(" ,")
    with _lock:
        items = _load()
        b = brand(page["url"]) if page else ""
        mine = next((t for t in items if not t.get("stopped") and b and (
            b == t.get("brand") or b in t["keywords"] or any(brand(u) == b for u in t.get("sources", [])))), None)
        if mine:  # another page of something already tracked (its dashboard, its rules): add it, don't start over
            if not mine.get("brand"):
                mine["brand"] = b
            if page["url"] not in mine.setdefault("sources", []):
                mine["sources"].insert(0, page["url"])
            text = re.sub(r"\s+", " ", page.get("text") or "")[:6000]
            if text and text[:200] not in (mine.get("page") or ""):
                mine["page"] = (text + "\n\n" + (mine.get("page") or ""))[:12000]
            _save(items)
            threading.Thread(target=refresh, args=(app, mine["id"]), kwargs={"first": False}, daemon=True).start()
            return f"That's part of {mine['name']}. I've added this page to it and I'm checking it for new dates."
        kw = list(dict.fromkeys([*([b] if b else []), *(w for w in _keywords(name) if w not in GENERIC)])) or _keywords(name)
        same = next((t for t in items if not t.get("stopped") and
                     ((b and b == t.get("brand")) or (not b and set(kw) & set(t["keywords"]) - GENERIC))), None)
        if same:
            return f"I'm already keeping track of {same['name']}."
        t = {"id": int(time.time()), "name": name[:1].upper() + name[1:], "keywords": kw, "started": time.time(),
             "timeline": [], "repo": None, "summary": "", "sources": [u for u in [page["url"], *page.get("links", [])] if not u.startswith("mail://")] if page else [], "updated": 0,
             "page": re.sub(r"\s+", " ", (page or {}).get("text") or "")[:6000], "brand": b}
        items.append(t)
        _save(items)
    threading.Thread(target=refresh, args=(app, t["id"], True), daemon=True, name="tracker").start()
    return f"Keeping track of {t['name']}. I'm reading its emails and finding the deadlines now."


def _mails(t: dict) -> list:
    from batsy import mail

    try:
        rows = mail.recent(24 * 60)
    except Exception:
        return []
    out = []
    for r in rows:
        hay = f"{r['sender']} {r['subject']} {(r['body'] or '')[:3000]}".lower()
        hits = [k for k in t["keywords"] if k in hay]
        if len(hits) >= 2 or (len(t["keywords"]) <= 2 and hits and len(hits[0]) >= 5):
            out.append(r)
    return out


def refresh(app, tid: int, first: bool = False) -> None:
    """Read its emails again; dates from them, else (once) from Claude reading its page and the web."""
    from batsy import mail, research

    t = next((x for x in _load() if x["id"] == tid), None)
    if not t:
        return
    rows = _mails(t)
    links = []
    for r in rows:
        for u in re.findall(r"https?://[^\s\"'<>\]\)]+", r["body"] or ""):
            base = re.sub(r"[?#].*$", "", u)  # never a personal invite token
            if base not in links and len(base) < 150 and not re.search(
                    r"unsubscribe|track|click|utm|mailto|accounts\.google|google\.com/accounts|//c\.gle/|//t\.co/|"
                    r"bit\.ly|lnkd\.in|list-manage|sendgrid|mailchimp", base):
                links.append(base)
    text = "\n\n".join(f"[{dt.datetime.fromtimestamp(r['t']):%d %b %Y}] {r['sender']}: {r['subject']}\n"
                       f"{re.sub(r'\s+', ' ', r['body'] or '')[:1200]}" for r in rows[:12])
    try:  # its pages in the browser (a hackathon that's only a website), and the page it was started from
        from batsy import browser

        for p in browser.search(t["keywords"]):
            base = re.sub(r"[?#].*$", "", p["url"])
            if base not in links:
                links.append(base)
    except Exception as e:
        log.debug("browser: %s", e)
    links = [*[u for u in t.get("sources", []) if u not in links], *links]
    if t.get("page"):  # the page it was started from (the extension sends its text): often the only source
        text = f"[its web page] {t['page']}\n\n{text}"
    timeline, summary = [], t.get("summary", "")
    if text:
        try:
            from batsy import browser

            ask = browser._now if first and t.get("page") else research._ask
            j = json.loads(ask(
                f"These emails / pages are about \"{t['name']}\", something Jonathan is taking part in. List every dated step "
                f"(registration, team formation, submission deadline, rounds, results, event days; a range like '4 November-2 December' is two steps, its start and its end) as JSON: "
                f'{{"summary": "one line: what it is", "timeline": [{{"what": "short", "when": "the email\'s own words '
                f'for the date, with the date if given"}}]}}. Only dates they state.\n\n{text[:6000]}', 500,
                json_mode=True))
            summary = j.get("summary") or summary
            for x in j.get("timeline") or []:
                if not isinstance(x, dict):  # (the model sometimes lists plain strings: it crashed the tracker)
                    x = {"what": str(x), "when": str(x)}
                words = str(x.get("when") or "")
                if not re.search(r"\d|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|monday|tuesday|wednesday|thursday|"
                                 r"friday|saturday|sunday|tomorrow", words, re.I):
                    continue  # "now", "weekly", "soon": not a date (they all became "today")
                when = mail.when_to_date(words)
                if when:
                    timeline.append({"what": str(x.get("what") or "")[:80], "when": when,
                                     "source": "page" if t.get("page") and not rows else "email",
                                     "changed": bool(re.search(r"extend|postpon|reschedul|new deadline|moved to|"
                                                               r"changed|delay", text, re.I))})
        except (ValueError, TypeError, OSError):
            pass
    from rapidfuzz import fuzz

    for r in rows:  # the mail reader found each mail's own deadline: the model dated a "deadline approaching" reminder
        due = (r["due"] or "").strip()  # as the day it arrived ("today"), not the 15th it names
        if not due:
            continue
        sent = dt.datetime.fromtimestamp(r["t"]).date().isoformat()
        timeline = [x for x in timeline if not (x["when"][:10] == sent and sent != due[:10]
                                                and fuzz.token_set_ratio(x["what"].lower(), r["subject"].lower()) >= 45)]
        what = "Submission deadline" if re.search(r"deadline|submi", r["subject"], re.I) else \
            re.sub(r"^[^\w(]+", "", r["subject"])[:60]  # (not the whole subject: it repeats the tracker's own name)
        timeline.append({"what": what, "when": due, "source": "email", "changed": False})
    future = [x for x in timeline if x["when"][:10] >= dt.date.today().isoformat()]
    if not any(re.search(r"submi|deadline|final|demo|close", x["what"], re.I) for x in future) \
            and (first or not t.get("asked_claude")) and (rows or links):
        web = _from_web(app, t, links)
        if web:
            timeline += web.get("timeline", [])
            summary = web.get("summary") or summary
            t["asked_claude"] = time.time()
    merged = _merge(t.get("timeline", []), timeline)
    with _lock:
        items = _load()
        cur = next(x for x in items if x["id"] == tid)
        old = {(x["when"][:10], x["what"]) for x in cur.get("timeline", [])}
        cur.update(timeline=merged, summary=summary, sources=links[:5], mails=len(rows), updated=time.time(),
                   asked_claude=t.get("asked_claude") or cur.get("asked_claude"))
        _save(items)
    new = [x for x in merged if (x["when"][:10], x["what"]) not in old and x["when"][:10] >= dt.date.today().isoformat()]
    _schedule(cur, merged)  # (only the key dates, each only once: see _schedule)
    _to_brain(cur)
    nxt = next((x for x in merged if x["when"][:10] >= dt.date.today().isoformat()), None)
    if first:
        app.announce(f"{cur['name']}: " + (f"next is {nxt['what']}, {_when(nxt['when'])}" if nxt else
                                         "I couldn't find its dates yet; I'll keep watching its emails")
                     + (f", and {len(merged) - 1} more dates under the clock." if len(merged) > 1 else "."))
    elif new:
        app.announce(f"New dates for {cur['name']}: " + "; ".join(f"{x['what']}, {_when(x['when'])}" for x in new[:3]))


RANK = {"you": -2, "changed": -1, "web": 0, "page": 1, "email": 2}  # you said so > a changed date > the site > ...


def _rank(x: dict) -> int:
    return RANK["changed"] if x.get("changed") and x.get("source") == "email" else RANK.get(x.get("source"), 3)


def _step(x: dict) -> str:
    return next((k for k in ("submi", "regist", "result", "winner", "final", "demo", "judg") if k in x["what"].lower()), "")


def _same(a: dict, b: dict) -> bool:
    """The same step, worded differently ("Submission deadline" / "Submission deadline for projects"), within a day."""
    from rapidfuzz import fuzz

    days = abs((dt.date.fromisoformat(a["when"][:10]) - dt.date.fromisoformat(b["when"][:10])).days)
    kind = lambda x: next((k for k in ("submi", "regist", "workshop", "result", "winner", "final", "demo", "judg", "start",
                                        "open", "clos", "end") if k in x["what"].lower()), "")  # noqa: E731
    return days <= 1 and (fuzz.token_set_ratio(a["what"].lower(), b["what"].lower()) >= 70 or
                          (kind(a) and kind(a) == kind(b) and days == 0))


def _merge(old: list[dict], new: list[dict]) -> list[dict]:
    """Never lose dates (a refresh finding none used to wipe them), never the same step twice. The official site
    (Claude read it: "web") wins; the small AI's reading of emails only adds what the site doesn't have, and never a
    date that's suspiciously far off (it put weekly workshops in 2027)."""
    have_web = any(x.get("source") == "web" for x in [*old, *new])
    horizon = (dt.date.today() + dt.timedelta(days=200)).isoformat()
    out: list[dict] = []
    for x in sorted([*old, *new], key=_rank):
        known = [y for y in [*old, *new] if y.get("source") in ("web", "page", "you")]
        moves = x.get("changed") and _step(x) and any(_step(y) == _step(x) for y in known)
        if x.get("source") == "email" and (x["when"][:10] > horizon or have_web and not moves):
            continue  # with the official timeline in hand, an email only counts when it moves a step that's on it
        if any(_same(x, y) for y in out):
            continue
        if _rank(x) < 0 and _step(x):  # a moved deadline (or yours): the old date for the same step goes
            out = [y for y in out if not (_step(y) == _step(x) and _rank(y) >= 0 and
                                          abs((dt.date.fromisoformat(y["when"][:10]) -
                                               dt.date.fromisoformat(x["when"][:10])).days) <= 7)]
        elif any(_step(x) and _step(y) == _step(x) and _rank(y) < 0 and
                 abs((dt.date.fromisoformat(y["when"][:10]) - dt.date.fromisoformat(x["when"][:10])).days) <= 7
                 for y in out):
            continue  # an older date for a step that's been moved
        out.append(x)
    return sorted(out, key=lambda x: x["when"])


def _from_web(app, t: dict, links: list[str]) -> dict | None:
    """Claude reads the event's page (and the web) for the official timeline. Once per tracked thing."""
    from batsy import claude_code

    brief = (f"Jonathan is taking part in \"{t['name']}\". Find its official timeline: registration, team formation, "
             f"submission deadline, rounds, demo / finale, results, with dates and times (IST). Start from these pages "
             f"if useful: {', '.join(links[:4]) or '(none)'}; then search the web. Reply with ONLY JSON: "
             f'{{"summary": "one line: what it is and the prize/theme", "timeline": [{{"what": "short", '
             f'"when": "YYYY-MM-DD HH:MM or YYYY-MM-DD"}}]}}. Leave out anything you can\'t confirm.')
    out = claude_code.run(brief, f"tracking: {t['name'][:30]}", timeout=600, cfg=app.cfg,
                          args=["--allowedTools", "WebSearch,WebFetch"])
    if claude_code.limited(out):
        return None
    m = re.search(r"\{.*\}", out or "", re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except ValueError:
        return None
    tl = []
    for x in j.get("timeline") or []:
        w = str(x.get("when") or "")
        if re.match(r"\d{4}-\d{2}-\d{2}", w):
            tl.append({"what": str(x.get("what") or "")[:80], "when": w[:16], "source": "web"})
    return {"summary": str(j.get("summary") or "")[:200], "timeline": tl}


KEY = re.compile(r"submi|deadline|due|clos|ends?\b|final|demo|result|shortlist", re.I)


NOT_KEY = re.compile(r"workshop|clinic|webinar|session|office hours|\bama\b|livestream|meetup|mixer|talk\b", re.I)


def key_dates(t: dict) -> list[dict]:
    """The dates that matter (deadlines, a round closing, the finale), not every step ("problem statement goes live")."""
    return [x for x in t.get("timeline", []) if KEY.search(x["what"]) and not NOT_KEY.search(x["what"])]


def _schedule(t: dict, items: list[dict]) -> None:
    """The key dates under the clock on their day, a reminder before each; each one only ever once."""
    from batsy.memory_store import get_store
    from batsy.tools import monitor

    done = set(t.get("scheduled", []))
    had = [{"when": k.split("|", 1)[0], "what": k.split("|", 1)[1]} for k in done]
    items = [x for x in items if KEY.search(x["what"]) and not NOT_KEY.search(x["what"]) and f"{x['when']}|{x['what']}" not in done
             and not any(_same(x, y) for y in had) and x["when"][:10] >= dt.date.today().isoformat()]
    if not items:
        return
    with _lock:
        all_ = _load()
        for y in all_:
            if y["id"] == t["id"]:
                y["scheduled"] = sorted(done | {f"{x['when']}|{x['what']}" for x in items})
        _save(all_)
    for x in items:
        day = x["when"][:10]
        get_store().add_agenda(day, f"{x['what']} ({t['name']})")
        when = dt.datetime.fromisoformat(x["when"]) if len(x["when"]) > 10 else None
        before = (when - dt.timedelta(hours=1)) if when else dt.datetime.combine(
            dt.date.fromisoformat(day) - dt.timedelta(days=1), dt.time(18, 0))
        if before > dt.datetime.now():
            monitor.add_reminder(before.timestamp(), f"{x['what']} for {t['name']}, {_when(x['when'])}")


def _to_brain(t: dict) -> None:
    """Everything about it in the brain: 02 Projects/Tracking/<name>.md (summary, every date, links, repo)."""
    try:
        from batsy import vault

        p = vault.path("projects") / "Tracking" / f"{vault.safe(t['name'])}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        if t.get("kind") == "project":  # steps (ticked as you go), parts, the wiring Claude drew
            steps = "\n".join(f"- [{'x' if x.get('done') else ' '}] {x['what']}"
                              + (f" ({x['progress']})" if x.get("progress") and not x.get("done") else "")
                              for x in (_with_prints(y) for y in t.get("steps", [])))
            md = (vault.frontmatter(type="project", started=dt.date.fromtimestamp(t["started"]).isoformat(),
                                    status="stopped" if t.get("stopped") else "active")
                  + f"# {t['name']}\n\n> {t.get('summary', '')}\n\n## Steps\n\n{steps or '- none yet'}\n\n## Parts\n\n"
                  + ("\n".join(f"- {x}" for x in t.get("parts", [])) or "- none yet")
                  + (f"\n\n## Wiring\n\n{t['wiring']}\n" if t.get("wiring") else "\n"))
            p.write_text(md)
            return
        rows = "\n".join(f"| {x['when'][:10]} | {x['when'][11:16] or ''} | {'✓ ' if is_done(t, x) else ''}{x['what']} | {x.get('source', '')} |"
                          for x in t.get("timeline", []))
        repo = t.get("repo") or {}
        md = (vault.frontmatter(type="tracking", started=dt.date.fromtimestamp(t["started"]).isoformat(),
                                status="stopped" if t.get("stopped") else "active")
              + f"# {t['name']}\n\n{t.get('summary', '')}\n\n## Dates\n\n| Date | Time | What | From |\n|---|---|---|---|\n"
              + (rows or "| | | none yet | |") + "\n\n## Links\n\n"
              + ("\n".join(f"- {u}" for u in t.get("sources", [])) or "- none") + "\n\n## Repo\n\n"
              + (f"[{repo['name']}]({repo['url']})" if repo else "not created yet") + "\n")
        p.write_text(md)
    except Exception as e:
        log.warning("tracking note: %s", e)


def _when(w: str) -> str:
    from batsy import mail

    return mail._when(w)


# --- GitHub: the repo, once it exists ----------------------------------------------------------------------------------
def _github(path: str):
    req = urllib.request.Request(f"https://api.github.com{path}", headers={"User-Agent": "batsy",
                                                                       "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def repo_exists(full: str) -> bool:
    """Through git and your own GitHub login (the system keyring), so a private repo counts too."""
    import os
    import subprocess

    try:
        return subprocess.run(["git", "ls-remote", f"https://github.com/{full}", "HEAD"], capture_output=True, timeout=20,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _git_stats(full: str) -> dict | None:
    """Commits today and the last push, from a small local mirror of the repo (works for private repos: the
    GitHub API without a token only sees public ones). Only the history, never the files (--filter=blob:none)."""
    import os
    import subprocess

    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    d = DATA_DIR / "repos" / (full.replace("/", "__") + ".git")
    try:
        if d.exists():
            subprocess.run(["git", "-C", str(d), "fetch", "--quiet", "--prune", "origin", "+refs/heads/*:refs/heads/*"],
                           capture_output=True, timeout=120, env=env)
        else:
            d.parent.mkdir(parents=True, exist_ok=True)
            if subprocess.run(["git", "clone", "--quiet", "--bare", "--filter=blob:none", f"https://github.com/{full}",
                               str(d)], capture_output=True, timeout=180, env=env).returncode:
                return None
        today = subprocess.run(["git", "-C", str(d), "log", "--all", "--since=midnight", "--format=%H"],
                               capture_output=True, text=True, timeout=30).stdout.split()
        last = subprocess.run(["git", "-C", str(d), "log", "--all", "-1", "--format=%cI|%an|%s"],
                              capture_output=True, text=True, timeout=30).stdout.strip()
        when, who, msg = (last.split("|", 2) + ["", "", ""])[:3]
        return {"today": len(today), "pushed": when or None, "last": msg[:80], "by": who}
    except (OSError, subprocess.TimeoutExpired) as e:
        log.debug("repo %s: %s", full, e)
        return None


def link_repo(t_id: int, full: str) -> None:
    with _lock:
        all_ = _load()
        for x in all_:
            if x["id"] == t_id:
                x["repo"] = {"name": full, "url": f"https://github.com/{full}"}
        _save(all_)
    threading.Thread(target=check_repos, daemon=True).start()


def check_repos() -> None:
    items = _load()
    changed = False
    try:
        repos = _github(f"/users/{GITHUB_USER}/repos?sort=created&per_page=30")
    except Exception as e:
        log.debug("github: %s", e)
        return
    for t in items:
        if t.get("stopped"):
            continue
        if not t.get("repo") and wants_repo(t):
            hit = next((r for r in repos if r.get("created_at", "") >= dt.datetime.fromtimestamp(t["started"] - 7 * 86400)
                        .strftime("%Y-%m-%d") and any(k in f"{r['name']} {r.get('description') or ''}".lower()
                                                     for k in t["keywords"])), None)
            if hit:
                t["repo"] = {"name": hit["full_name"], "url": hit["html_url"]}
                changed = True
        if t.get("repo"):
            got = _git_stats(t["repo"]["name"])
            if got:
                t["repo"].update(got)
                changed = True
    if changed:
        with _lock:
            cur = {x["id"]: x for x in _load()}
            for t in items:
                if t["id"] in cur:
                    cur[t["id"]]["repo"] = t.get("repo")
            _save(list(cur.values()))


def start_watching(app) -> None:
    def loop():
        n = 0
        while True:
            try:
                if active():
                    check_repos()
                    if n % 6 == 0:  # every 3 hours: the emails again (new ones also refresh straight away)
                        for t in active():
                            if t.get("kind") != "project":  # (a project has no emails or web pages to read)
                                refresh(app, t["id"])
            except Exception:
                log.exception("tracker")
            n += 1
            time.sleep(1800)

    threading.Thread(target=loop, daemon=True, name="tracker-watch").start()


# --- what it shows -------------------------------------------------------------------------------------------------------
# what you've already done takes its deadline off the countdown: "I registered" -> "Registrations close" is done
STEPS = {"regist": r"regist|sign(?:ed)? ?up|enrol", "submi": r"submi", "team": r"team"}
FIX = re.compile(r"\b(?:it |the (?:submission|deadline|hackathon|event|thing) )?(?P<verb>ends|ending|closes|is due|due|"
                 r"deadline is|submission is|starts|opens|results? (?:are|is|come out))\s+(?:on\s+)?"
                 r"(?P<when>(?:today|tonight|tomorrow|on |this |next |\d|mon|tue|wed|thu|fri|sat|sun|jan|feb|mar|apr|may|"
                 r"jun|jul|aug|sep|oct|nov|dec).*)$")
DID = re.compile(r"\b(?:i|we)(?:'ve| have)? (?:just |already |finally )?(?P<verb>registered|signed up|enrolled|"
                 r"submitted|formed (?:a |our )?team|made (?:a |our )?team|joined (?:a |the )?team)\b"
                 r"|\b(?:is |was |got |been |all |now )?(?P<verb2>submitted|registered)\b")  # "scaler hack submitted"


def _kind(text: str) -> str:
    return next((k for k, rx in STEPS.items() if re.search(rx, text, re.I)), "")


def is_done(t: dict, x: dict) -> bool:
    return f"{x['when']}|{x['what']}" in t.get("done", []) or (_kind(x["what"]) and _kind(x["what"]) in t.get("did", []))


def mark_did(t_id: int, kind: str) -> list[dict]:
    """Every step of that kind is done (and its to-do ticked): it leaves the countdown and the cockpit."""
    from batsy.memory_store import get_store

    with _lock:
        items = _load()
        t = next(x for x in items if x["id"] == t_id)
        t["did"] = sorted(set(t.get("did", [])) | {kind})
        _save(items)
    steps = [x for x in t.get("timeline", []) if _kind(x["what"]) == kind]
    st = get_store()
    for x in steps:
        for d in {x["when"][:10], dt.date.today().isoformat()}:
            for r in st.agenda_for(d):
                if not r["done"] and f"({t['name']})" in r["text"] and _kind(r["text"]) == kind:
                    st.tick_agenda(r["id"])
    _to_brain(t)
    return steps


def _printing_now() -> tuple[str, float] | None:
    """(the model printing now, its %), from the print stream."""
    try:
        from batsy import printstream

        d = json.loads(printstream.STATUS.read_text())
        if d.get("state") in ("printing", "paused", "starting"):
            return (d.get("job") or "").split(" · ")[0], round(100 * d.get("line", 0) / (d.get("total") or 1))
    except (OSError, ValueError):
        pass
    return None


def _printed() -> set[str]:
    """Every model that finished printing (print history + the stream's last finished print)."""
    from batsy.config import DATA_DIR

    done = set()
    try:
        from batsy import printstream

        d = json.loads(printstream.STATUS.read_text())
        if d.get("state") == "done":
            done.add((d.get("job") or "").split(" · ")[0].lower())
    except (OSError, ValueError):
        pass
    try:
        for x in json.loads((DATA_DIR / "prints" / "finished.json").read_text()):
            done.add(x.lower())
    except (OSError, ValueError):
        pass
    return done


def _named_after(model: str, project: str) -> bool:
    """A model named for the project: "photo cube 1 turned" is the Photo cube's (every word of the project's name)."""
    words = [w for w in re.findall(r"[a-z0-9]+", project.lower()) if len(w) > 1]
    return bool(words) and all(re.search(rf"\b{w}", model.lower()) for w in words)


def print_finished(job: str) -> None:
    """A print finished (printer3d): remembered, so a project's "print these" step can count it."""
    from batsy.config import DATA_DIR

    f = DATA_DIR / "prints" / "finished.json"
    try:
        have = json.loads(f.read_text())
    except (OSError, ValueError):
        have = []
    name = (job or "").split(" · ")[0]
    if name and name not in have:
        f.write_text(json.dumps([*have, name][-500:]))
    with _lock:  # a step whose models are all printed now ticks itself
        items = _load()
        matched = False
        for t in items:
            for st in t.get("steps", []):
                if st.get("items") and not st.get("done") and all(i.lower() in _printed() | {name.lower()} for i in st["items"]):
                    st["done"] = matched = True
        if not matched:  # "photo cube 1 turned" printed: the photo cube's next print step is done (and its design)
            for t in items:
                if t.get("kind") != "project" or not _named_after(name, t["name"]):
                    continue
                steps = t.get("steps", [])
                k = next((i for i, st in enumerate(steps) if not st.get("done") and not st.get("items")
                          and re.match(r"print\b", st["what"], re.I)), None)
                if k is not None:
                    for st in steps[:k + 1]:
                        if not st.get("done") and not st.get("items") and re.match(r"(design|model|draw|print)\b", st["what"], re.I):
                            st["done"] = True
                    steps[k]["items"] = [name]
                    log.info("print %r finished: %s step %r done", name, t["name"], steps[k]["what"])
        _save(items)
    for t in active():
        if t.get("kind") == "project":
            _to_brain(t)


def _with_prints(step: dict) -> dict:
    """A step with models to print: how many are printed, and which one is printing now."""
    if not step.get("items"):
        return step
    done = _printed()
    got = [i for i in step["items"] if i.lower() in done]
    now = _printing_now()
    printing = next((i for i in step["items"] if now and i.lower() == now[0].lower()), None)
    return {**step, "printed": got, "printing": printing, "printing_pct": now[1] if printing else None,
            "progress": f"{len(got)} of {len(step['items'])} printed" + (f", {printing} printing {now[1]}%" if printing else "")}


def status(t: dict) -> dict:
    if t.get("kind") == "project":
        steps = [_with_prints(x) for x in t.get("steps", [])]
        cur = next((x for x in steps if not x.get("done")), None)
        nxt = (cur["what"] + (f" ({cur['progress']})" if cur.get("progress") else "")) if cur else None
        return {"name": t["name"], "kind": "project", "steps": steps, "done": sum(1 for x in steps if x.get("done")),
                "total": len(steps), "next_step": nxt, "parts": t.get("parts", []), "repo": t.get("repo"),
                "round": None, "end": None, "left_s": None, "next": None, "final": None}
    today = dt.date.today().isoformat()
    future = [x for x in t.get("timeline", []) if x["when"][:10] >= today and not is_done(t, x)]
    nxt = future[0] if future else None
    final = next((x for x in reversed(t.get("timeline", [])) if re.search(r"submi|deadline|final|demo", x["what"], re.I)),
                 (t.get("timeline") or [None])[-1])
    left = None
    if nxt:
        target = dt.datetime.fromisoformat(nxt["when"] if len(nxt["when"]) > 10 else nxt["when"] + "T23:59")
        left = int((target - dt.datetime.now()).total_seconds())
    keys = [x for x in key_dates(t) if x["when"][:10] >= today and not is_done(t, x)]
    if keys and len(keys[0]["when"]) > 10 and dt.datetime.fromisoformat(keys[0]["when"]) < dt.datetime.now():
        keys = keys[1:]  # tonight's 11:59 pm has passed: on to the next one
    rnd = keys[0] if keys else None  # the nearest deadline: this round's end
    end = (key_dates(t) or t.get("timeline") or [None])[-1]  # the whole thing's last key date
    if rnd:
        target = dt.datetime.fromisoformat(rnd["when"] if len(rnd["when"]) > 10 else rnd["when"] + "T23:59")
        left = int((target - dt.datetime.now()).total_seconds())
    return {"name": t["name"], "round": rnd, "end": end, "left_s": left if rnd else None, "repo": t.get("repo"),
            "next": nxt, "final": final}


KINDS = {"hackathon", "course", "competition", "contest", "challenge", "fest", "program", "programme", "internship",
         "olympiad", "bootcamp", "exam", "application"}  # what it is, not which one
DOING = re.compile(r"\bi(?:'m| am) (?:doing|in|participating in|taking part in|working on|registered for|joining) "
                   r"(?:the |a |this )?.*?\b(?:hackathon|course|competition|contest|challenge|fest|program(?:me)?|"
                   r"internship|olympiad|bootcamp)\b")


def _heard(items: list[dict], n: str) -> dict | None:
    """Its name as the mic heard it: "core chain" for QoreChain, "scalar" for Scaler (letters, not spelling)."""
    import difflib

    words = re.findall(r"[a-z0-9]+", n)
    grams = {"".join(words[i:i + k]) for k in (1, 2, 3) for i in range(len(words))}
    best, score = None, 0.0
    for t in items:
        for k in [t.get("brand") or "", *t["keywords"]]:
            if len(k) < 5 or k in GENERIC | KINDS:
                continue
            for g in grams:
                r = difflib.SequenceMatcher(None, g, k).ratio()
                if r > score:
                    best, score = t, r
    return best if score >= 0.8 else None


REPO_MADE = re.compile(r"\b(?:created|made|started|set up|setup|opened) (?:a |the |my |our )?(?:new )?"
                       r"(?:repo|repository|repertof|repertoire|ripo|report|git ?hub repo)\b(?:.*?\b(?:name is|called|named) "
                       r"(?P<repo>[\w./ -]{3,40}?))?[.!]?$")


BUILDING = re.compile(r"\bi(?:'m| am) (?:building|making|designing|creating|working on|putting together) "
                      r"(?:a |an |my |the |this )?(?P<what>[a-z0-9][\w -]{2,40}?)(?=[.,!?]| so\b| and\b| for\b| with\b|$)")
DIAGRAM = re.compile(r"\b(?:diagram|schematic|circuit|wiring|connections?|pinout)\b")


# an order for the printer or slicer ("reslice the fam litho", "print vinma"): never answered with a project's progress
COMMAND = re.compile(r"\b(?:re-?slice|slice|slicing|re-?print|print it|print the|print (?:a|an|my|this|that|vin|fam)|"
                     r"cancel|stop|pause|resume|send|move|delete|scale|rotate|turn|lay|open|show me|load)\b")


SHOW = re.compile(r"\b(?:show|open|see|where'?s|where is|get|pull up|bring up)\b.*\b(?:circuit|wiring|schematic|diagram|connections)\b")


def show_wiring(app, t: dict) -> str:
    """The project's note in Obsidian, and its schematic on the laptop's screen."""
    from batsy import vault

    if not t.get("wiring"):
        return f"{t['name']} doesn't have a wiring diagram yet. Say draw the wiring for {t['name']}."
    note = vault.path("projects") / "Tracking" / f"{vault.safe(t['name'])}.md"
    vault.open_note(note)
    conns = connections(t["wiring"])
    try:  # just what goes to what (the drawing and the maths stay in the note)
        app.show_visual("card", f"{t['name']}: what goes to what | " + ("\n".join(conns) if conns else t["wiring"][:1500]))
    except Exception:
        pass
    return (f"{len(conns)} connections for the {t['name']} are on your screen, and in the note in Obsidian."
            if conns else f"The {t['name']} wiring is on your screen, and in the note in Obsidian.")


def connections(md: str) -> list[str]:
    """The pin-to-pin list from a wiring note: "Battery + → TTP223 VCC", one line each, no formatting."""
    sec = re.search(r"##[^\n]*connections?[^\n]*\n(.*?)(?=\n## |\Z)", md, re.S | re.I)
    lines = re.findall(r"^\s*\d+\.\s+(.+)$", sec.group(1) if sec else "", re.M)
    return [re.sub(r"\*\*|`", "", x).strip() for x in lines]


def handle(app, n: str) -> str | None:
    if SHOW.search(n):  # "show me the circuit diagram for the photo cube": the note opened there, the schematic on screen
        proj = [x for x in active() if x.get("kind") == "project"]
        t = next((x for x in proj if any(re.search(rf"\b{k}\b", n) for k in x["keywords"])), None) or \
            _heard(proj, n) or (proj[0] if len(proj) == 1 else None)
        if t:
            return show_wiring(app, t)
    b = BUILDING.search(n)
    if b and re.search(r"\b(?:track|keep (?:an )?eye)\b", n):  # a project of yours: steps and parts, no emails, no dates
        return start_project(app, b.group("what"), n)
    m = START.search(n)
    if m and not re.match(r"(?:how|what|when|is)\b", n):
        name = (m.group("name") or m.group("name2") or "").strip()
        if name and not re.match(r"(?:it|this|that|of it|my (?:email|print|printer))$", name) \
                and not re.match(r"(?:this|that|it)\b(?! (?:hackathon|event|page|site|course|contest|challenge))", name):
            return start(app, name)
    items = active()
    if not items:
        return None
    t = next((x for x in items if any(re.search(rf"\b{k}\b", n) for k in x["keywords"] if k not in GENERIC | KINDS)),
             None) or _heard(items, n) or \
        (items[0] if len(items) == 1 and re.search(r"\b(?:hackathon|it|the event|tracking)\b", n) else None)
    fix = FIX.search(n)
    if fix and t:
        from batsy import mail

        words = re.sub(r"\b(\d{1,2})[ :]?(\d{2})\s*(am|pm)\b", r"\1:\2 \3", fix.group("when"))  # "1159 pm" (as heard)
        when = mail.when_to_date(words)
        if when:
            what = {"start": "Starts", "open": "Opens", "result": "Results"}.get(fix.group("verb")[:5].rstrip("s"),
                                                                                "Submission deadline")
            x = {"what": what, "when": when, "source": "you"}
            with _lock:
                all_ = _load()
                cur = next(y for y in all_ if y["id"] == t["id"])
                cur["timeline"] = _merge(cur.get("timeline", []), [x])
                _save(all_)
            _schedule(cur, [x])
            _to_brain(cur)
            return f"Got it. {t['name']}: {what.lower()} {_when(when)}. That's what the cockpit counts down to now."
    if not t and not COMMAND.search(n):  # "out of the four lithophanes…": a project step's models (a remark, not an order)
        def about(x: dict) -> bool:
            for st in x.get("steps", []):
                names = [i.lower() for i in st.get("items", [])]
                if any(i in n for i in names) or (names and re.search(r"\blith|\bpanes?\b|\bpanels?\b", n)
                                                   and re.search(r"lith|pane|panel", st["what"].lower())):
                    return True
            return False

        t = next((x for x in items if x.get("kind") == "project" and about(x)), None)
        if t:
            s = status(t)
            st = next((x for x in s["steps"] if x.get("items")), None)
            if st:
                left = [i for i in st["items"] if i not in st.get("printed", []) and i != st.get("printing")]
                return (f"{t['name']}: {st['progress']}."
                        + (f" Still to print: {', '.join(left)}." if left else "")
                        + (f" Next after that: {next((x['what'].lower() for x in s['steps'] if not x.get('done') and x is not st), '')}." if not left else ""))
    if t and t.get("kind") == "project" and re.search(r"\b(?:finished|done|completed|printed|designed|wired|built|made|"
                                                      r"assembled|soldered|ready)\b", n):
        from rapidfuzz import fuzz

        open_ = [x for x in t.get("steps", []) if not x.get("done")]
        best = max(open_, key=lambda x: fuzz.token_set_ratio(x["what"].lower(), n), default=None)
        if best and fuzz.token_set_ratio(best["what"].lower(), n) >= 55:
            with _lock:
                all_ = _load()
                for x in all_:
                    if x["id"] == t["id"]:
                        for st in x["steps"]:
                            if st["what"] == best["what"]:
                                st["done"] = True
                        cur = x
                _save(all_)
            _to_brain(cur)
            nxt = next((x["what"] for x in cur["steps"] if not x.get("done")), None)
            return f"Ticked off: {best['what']}." + (f" Next: {nxt}." if nxt else f" That's every step of {t['name']} done.")
    did = DID.search(n)
    if did:
        kind = _kind(did.group("verb") or did.group("verb2")) or "team"
        cands = [t] if t else [x for x in items if any(_kind(y["what"]) == kind and y["when"][:10] >= dt.date.today().isoformat()
                                                        and not is_done(x, y) for y in x.get("timeline", []))]
        if len(cands) == 1:
            who = cands[0]
            steps = mark_did(who["id"], kind)
            nxt = status(next(x for x in _load() if x["id"] == who["id"]))["round"]
            return (f"Nice. {who['name']}: {', '.join(x['what'] for x in steps[:2]) or kind} is done."
                    + (f" Next: {nxt['what']}, {_when(nxt['when'])}." if nxt else ""))
        if len(cands) > 1:
            return f"For which one, {' or '.join(x['name'] for x in cands[:3])}?"
    doing = DOING.search(n)
    if not t and doing:  # "I'm doing the course in hackathon": a name the mic got wrong. Ask, don't chat about it.
        names = " or ".join(x["name"] for x in items[:3])
        return f"Which one, {names}? Or open its website and say keep track of this."
    if not t:
        return None
    if doing and not re.search(r"\b(?:how|what|when|status|update|deadline|due)\b", n):
        n += " status"  # "I'm doing the QoreChain fest": tell him where it's at
    m = re.search(r"\b(?:its |the |my )?(?:repo|repository)(?: for it)? (?:is|called|named) (?P<repo>[\w./-]+)", n) or \
        (REPO_MADE.search(n) if REPO_MADE.search(n) and REPO_MADE.search(n).group("repo") else None)
    if m:  # "the hackathon repo is voice-india" / "I created a repo for Scaler, its name is vanigakural"
        name = re.sub(r"[^\w./-]", "", m.group("repo").replace(" ", ""))
        full = name if "/" in name else f"{GITHUB_USER}/{name}"
        if not repo_exists(full):  # misheard, or not pushed yet: never link a repo that isn't there
            return (f"I can't find a repo called {m.group('repo')} on your GitHub. Type its name in the Batsy app, "
                    f"like: the {t['name']} repo is <name>.")
        link_repo(t["id"], full)
        return f"Linked {name} to {t['name']}. I'll show its commits in the cockpit."
    if REPO_MADE.search(n):  # "I created a repo for it" (no name): the newest repo on GitHub, if it's new
        return f"What's the repo called? Say: the {t['name']} repo is, and its name. Or type it in the app."
    if re.search(r"\b(?:stop|don'?t|no longer) (?:keep(?:ing)? )?track", n):
        with _lock:
            all_ = _load()
            for x in all_:
                if x["id"] == t["id"]:
                    x["stopped"] = time.time()
            _save(all_)
        return f"Stopped keeping track of {t['name']}."
    if re.search(r"\b(?:how'?s|how is|what'?s left|status|update|when'?s|deadline|due)\b", n):
        s = status(t)  # the same two dates the cockpit shows: this round's deadline, and when it all ends
        if t.get("kind") == "project":
            return (f"{t['name']}: {s['done']} of {s['total']} steps done."
                    + (f" Next: {s['next_step'][:1].lower() + s['next_step'][1:]}." if s["next_step"] else " Every step is done.")
                    + (" The wiring is in your brain note." if t.get("wiring") else ""))
        bits = [f"{t['name']}:"]
        if s["round"]:
            days = (s["left_s"] or 0) // 86400
            bits.append(f"{s['round']['what']}, {_when(s['round']['when'])}"
                        + (f", {days} days left." if days >= 2 else ", less than 2 days left." if s["left_s"] is not None else "."))
        if s["end"] and s["end"] != s["round"]:
            bits.append(f"It ends with {s['end']['what'][:1].lower() + s['end']['what'][1:]}, {_when(s['end']['when'])}.")
        if not s["round"] and not s["end"]:
            bits.append("I haven't found its dates yet.")
        r = s["repo"]
        if r:
            bits.append(f"Your repo {r['name'].split('/')[-1]} has {r.get('today', 0)} commits today.")
        elif wants_repo(t):
            bits.append("I'll link your GitHub repo as soon as you create it.")
        return " ".join(bits)
    return None
