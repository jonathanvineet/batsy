"""Hackathon radar: every morning Batsy reads the hackathon sites, keeps the best ones, and posts them in the group.

  5-7 AM   the check: each source page is fetched (public pages only), Claude reads them and lists the events in them
           (name, organiser, field, prize, deadline, eligibility, travel, link; only what the page says), then the
           events are scored against the preferences and stored (table `hackathons`, and a brain note).
  9 AM     the digest: the best new or still-open ones go to the group (World's Finest) in a short message.
  anytime  `erp_hackathons` (check now / list / preferences / sources) from the chat.

Preferences and sources live in ~/.local/share/batsy/shop/hackathon_prefs.json so they can be changed by talking to Batsy.
Nothing personal goes out: only the public page text is sent to Claude.
"""
import datetime as dt
import html
import json
import logging
import re
import threading
import time
import urllib.request

from batsy.config import DATA_DIR
from batsy.shop import db

log = logging.getLogger("batsy.hackathons")
PREFS = DATA_DIR / "shop" / "hackathon_prefs.json"
STATE = DATA_DIR / "shop" / "hackathon_state.json"
UA = "Mozilla/5.0 (X11; Linux x86_64) Batsy hackathon radar"

DEFAULT = {
    "interests": ["hardware", "robotics", "blockchain", "web3", "ai", "machine learning", "iot", "drones", "space"],
    "min_prize_usd": 1000,
    "regions": "India and worldwide (online counts)",
    "audience": "undergraduate students and independent builders",
    "prefer_travel_funded": True,
    "check_hours": [5, 6],      # the check runs once, in this window
    "digest_hour": 9,
    "group": "finest",          # World's Finest
    "top": 6,
    "sources": {
        "Devpost": "https://devpost.com/api/hackathons?status[]=open&status[]=upcoming&order_by=prize-amount&per_page=30",
        "Hackathon Radar": "https://www.hackathonradar.com/",
        "HackathonFinder": "https://www.hackathonfinder.in/",
        "Techsnap": "https://techsnap.in/hackathons",
        "Unstop": "https://unstop.com/hackathons",
        "Devfolio": "https://devfolio.co/hackathons",
        "MLH": "https://mlh.io/seasons/2027/events",
        "ETHGlobal": "https://ethglobal.com/events",
        "Hack Club": "https://hackathons.hackclub.com/",
        "lablab.ai": "https://lablab.ai/event",
        "Junction": "https://www.junction.fi/",
        "TAIKAI": "https://taikai.network/hackathons",
        "Hack2skill": "https://hack2skill.com/",
        "Smart India Hackathon": "https://sih.gov.in/",
        "MyGov Innovate": "https://innovateindia.mygov.in/",
        "NASA Space Apps": "https://www.spaceappschallenge.org/",
        "NASA Prizes and Challenges": "https://www.nasa.gov/directorates/stmd/prizes-challenges-crowdsourcing-program/",
        "iDEX": "https://idex.gov.in/",
        "Challenge.gov": "https://www.challenge.gov/",
        "Imagine Cup": "https://imaginecup.microsoft.com/",
        "Google Solution Challenge": "https://developers.google.com/community/gdsc-solution-challenge",
        "RoboNation": "https://robonation.org/robonation-programs/",
        "SUAS": "https://suas-competition.org/",
        "Kaggle": "https://www.kaggle.com/competitions",
        "CTFtime": "https://ctftime.org/event/list/upcoming",
    },
}


def prefs() -> dict:
    try:
        got = json.loads(PREFS.read_text())
    except (OSError, ValueError):
        got = {}
    return {**DEFAULT, **got}


def save_prefs(p: dict) -> None:
    PREFS.parent.mkdir(parents=True, exist_ok=True)
    PREFS.write_text(json.dumps(p, indent=1, ensure_ascii=False))


def _tables() -> None:
    db.run("""CREATE TABLE IF NOT EXISTS hackathons (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT UNIQUE, name TEXT,
              organiser TEXT, field TEXT, prize TEXT, prize_usd REAL, deadline TEXT, mode TEXT, eligibility TEXT,
              travel TEXT, link TEXT, source TEXT, score REAL, first_seen REAL, last_seen REAL, posted REAL)""")
    try:
        db.run("ALTER TABLE hackathons ADD COLUMN queued REAL")
    except Exception:
        pass


def _text(raw: str, limit: int, base: str = "") -> str:
    from urllib.parse import urljoin

    raw = re.sub(r"(?is)<(script|style|svg|noscript)[^>]*>.*?</\1>", " ", raw)
    # keep where each link goes: "<a href=/x>Name</a>" -> "Name (https://site/x)", or the page's events have no address
    raw = re.sub(r"(?is)<a\s[^>]*?href=[\"']([^\"'#][^\"']*)[\"'][^>]*>(.*?)</a>",
                 lambda m: f" {m.group(2)} ({urljoin(base, html.unescape(m.group(1)))}) " if not m.group(1).startswith(("mailto:", "javascript:")) else m.group(2), raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(raw)).strip()[:limit]


def _fetch(url: str, limit: int = 14000) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        body = r.read(3_000_000).decode("utf-8", "replace")
    if body.lstrip().startswith("{") and '"hackathons"' in body[:200]:  # Devpost's own list
        try:
            out = []
            for h in json.loads(body)["hackathons"]:
                out.append(f"{h.get('title')} | {(h.get('displayed_location') or {}).get('location')} | {h.get('submission_period_dates')} | "
                           f"prize {re.sub('<[^>]+>', '', str(h.get('prize_amount') or ''))} | themes: "
                           f"{', '.join(t['name'] for t in h.get('themes', []))} | {h.get('organization_name')} | {h.get('url')}")
            return "\n".join(out)[:limit]
        except Exception:
            pass
    return _text(body, limit, url)


def _json_list(txt: str) -> list:
    m = re.search(r"\[.*\]", txt, re.S)
    if not m:
        return []
    try:
        got = json.loads(m.group(0))
        return got if isinstance(got, list) else []
    except ValueError:
        return []


def _usd(prize: str) -> float:
    """A prize like '$50,000', '₹5 lakh', '€10k' -> dollars (rough)."""
    s = (prize or "").lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(k|m|lakh|lac|crore|cr)?\b", s)
    if not m:
        return 0.0
    v = float(m.group(1)) * {"k": 1e3, "m": 1e6, "lakh": 1e5, "lac": 1e5, "crore": 1e7, "cr": 1e7}.get(m.group(2) or "", 1)
    if "₹" in s or "inr" in s or m.group(2) in ("lakh", "lac", "crore", "cr"):
        return v / 84
    if "€" in s or "eur" in s:
        return v * 1.05
    if "£" in s or "gbp" in s:
        return v * 1.25
    return v


def _score(e: dict, p: dict) -> float:
    s = 0.0
    blob = " ".join(str(e.get(k, "")) for k in ("name", "field", "organiser")).lower()
    s += min(sum(1 for i in p["interests"] if i.lower() in blob), 3) * 12
    usd = _usd(str(e.get("prize") or ""))
    e["prize_usd"] = usd
    s += min(usd / max(p["min_prize_usd"], 1), 10) * 6 if usd else 0
    if p.get("prefer_travel_funded") and re.search(r"fully|funded|travel|lodging|accommodation", str(e.get("travel", "")), re.I):
        s += 12
    el = str(e.get("eligibility", "")).lower()
    if re.search(r"undergrad|student|open to all|anyone|everyone|open", el):
        s += 6
    if re.search(r"professional only|employees only|invite", el):
        s -= 20
    if re.search(r"india|online|global|worldwide|virtual", f"{e.get('mode', '')} {e.get('field', '')} {el}", re.I):
        s += 4
    try:
        left = (dt.date.fromisoformat(str(e.get("deadline") or "")[:10]) - dt.date.today()).days
        if left < 0:
            return -1
        s += 8 if left <= 21 else 4 if left <= 60 else 0
    except ValueError:
        s -= 3
    return s


PROMPT = """You are reading the public text of hackathon and competition websites. List every hackathon, engineering
competition, prize challenge or buildathon that appears in the text and is open for registration or submission now, or
starts in the coming months. Use ONLY what the text says: never invent a date, prize or link; leave a field "" if the
text does not give it. Reply with ONLY a JSON array (no prose), each item:
{{"name":"","organiser":"","field":"hardware|ai|blockchain|software|robotics|space|cyber|other, plus a few words","prize":"as written, with currency","deadline":"YYYY-MM-DD registration or submission deadline, or empty","mode":"online|offline|hybrid","eligibility":"short","travel":"fully funded|partly funded|self-funded|empty","link":"the event's own page, taken from the (address) after its name in the text; empty only if none is shown","source":"the SOURCE name it was read from"}}
Today is {today}. Skip anything that already ended. Skip a site's own marketing; keep real events.

{pages}"""


def _extract(app, batch: list) -> list[dict]:
    from batsy import claude_code

    pages = "\n\n".join(f"=== SOURCE: {n} ({u}) ===\n{t}" for (n, u), t in batch)
    out = claude_code.run(PROMPT.format(today=dt.date.today().isoformat(), pages=pages), "hackathon radar", timeout=420,
                          cfg=getattr(app, "cfg", None))
    return [e for e in _json_list(out) if isinstance(e, dict) and e.get("name")]


def _page_of(e: dict, batch: list) -> str:
    """No link for an event: at least the page it was read on (the source whose name the model gave, else the first)."""
    for (n, u), _t in batch:
        if n.lower() in str(e.get("source", "")).lower():
            return u
    return ""


def check(app, only: str = "") -> dict:
    """Read every source, extract, score, store. -> {read, failed, found, new}."""
    _tables()
    p = prefs()
    fetched, failed = [], []
    for name, url in p["sources"].items():
        if only and only.lower() not in name.lower():
            continue
        try:
            t = _fetch(url)
            if len(t) <= 400 or re.search(r"verify you are human|security check|enable javascript", t[:600], re.I):
                from batsy import webread  # a page that needs a browser: opened in a real one (never past a bot check)

                t = webread.render(url, limit=14000)
                if re.search(r"confirm you are human|verify you are human|security check|not a bot", t[:600], re.I):
                    t = ""  # the site asks for a human: left alone
            (fetched if len(t) > 400 else failed).append(((name, url), t) if len(t) > 400 else name)
        except Exception as e:
            log.info("hackathons: %s: %s", name, e)
            failed.append(name)
    found, new, now, changed = 0, 0, time.time(), []
    for i in range(0, len(fetched), 6):
        batch = fetched[i:i + 6]
        try:
            events = _extract(app, batch)
        except Exception:
            log.exception("hackathons: extract")
            continue
        src = ", ".join(b[0][0] for b in batch)
        for e in events:
            sc = _score(e, p)
            if sc < 0:
                continue
            found += 1
            key = re.sub(r"[^a-z0-9]+", "", f"{e.get('name', '')}{str(e.get('deadline', ''))[:7]}".lower())[:80]
            vals = dict(name=str(e.get("name"))[:160], organiser=str(e.get("organiser", ""))[:120], field=str(e.get("field", ""))[:120],
                        prize=str(e.get("prize", ""))[:120], prize_usd=e.get("prize_usd", 0), deadline=str(e.get("deadline", ""))[:10],
                        mode=str(e.get("mode", ""))[:30], eligibility=str(e.get("eligibility", ""))[:160],
                        travel=str(e.get("travel", ""))[:60], link=(str(e.get("link", "")) or _page_of(e, batch))[:300], source=src[:120], score=sc, last_seen=now)
            row = db.q("SELECT id, queued, deadline, prize, link FROM hackathons WHERE key = ?", (key,))
            if row and row[0]["queued"] and (vals["deadline"] != (row[0]["deadline"] or "") and vals["deadline"] or
                                              vals["prize"] != (row[0]["prize"] or "") and vals["prize"]):
                changed.append(f"{vals['name']}: " + "; ".join(x for x in (
                    vals["deadline"] != (row[0]["deadline"] or "") and vals["deadline"] and f"deadline now {dmy(vals['deadline'])} (was {dmy(row[0]['deadline']) or 'not listed'})",
                    vals["prize"] != (row[0]["prize"] or "") and vals["prize"] and f"prize now {vals['prize']} (was {row[0]['prize'] or 'not listed'})") if x))
            if row:
                db.run("UPDATE hackathons SET " + ", ".join(f"{k} = ?" for k in vals) + " WHERE id = ?", (*vals.values(), row[0]["id"]))
            else:
                db.insert("hackathons", key=key, first_seen=now, **vals)
                new += 1
    _note(p)
    if changed:  # something on the watch list moved
        try:
            from batsy.shop import whatsapp

            whatsapp.say(app, "Changed on the watch list:\n" + "\n".join(changed), group=p.get("group", ""))
        except Exception:
            log.exception("hackathons: change notice")
    log.info("hackathons: read %d sources (%d failed), %d events, %d new", len(fetched), len(failed), found, new)
    return {"read": len(fetched), "failed": failed, "found": found, "new": new}


def best(n: int = 6, only_unposted: bool = False) -> list[dict]:
    _tables()
    sql = "SELECT * FROM hackathons WHERE last_seen > ? AND (deadline = '' OR deadline >= ?)" + (" AND posted IS NULL" if only_unposted else "")
    return db.q(sql + " ORDER BY score DESC LIMIT ?", (time.time() - 3 * 86400, dt.date.today().isoformat(), n))


def search(q: str, n: int = 8) -> list[dict]:
    """The stored ones that fit a question: 'IRL / in person / offline', 'hardware', 'blockchain', 'India', a name."""
    q = (q or "").lower()
    pool = best(200)
    want_irl = bool(re.search(r"\birl\b|in[- ]person|offline|on[- ]site|physical|hybrid|travel", q))
    words = [w for w in re.findall(r"[a-z0-9]+", q) if len(w) > 2 and w not in {"irl", "person", "offline", "any", "anything", "the", "that", "are", "for", "and", "hackathon", "hackathons", "show", "what", "which", "any"}]
    out = []
    for h in pool:
        mode = str(h.get("mode", "")).lower()
        blob = " ".join(str(h.get(k, "")) for k in ("name", "organiser", "field", "eligibility", "prize")).lower()
        if want_irl and not re.search(r"offline|in[- ]person|hybrid|on[- ]site", mode):
            continue
        if words and not any(w in blob for w in words):
            continue
        out.append(h)
    return out[:n]


def dmy(d: str) -> str:
    """2027-02-01 -> 01-02-2027 (the way it is written in India)."""
    try:
        return dt.date.fromisoformat(str(d)[:10]).strftime("%d-%m-%Y")
    except ValueError:
        return str(d or "")


def remember(rows: list[dict]) -> None:
    """The list just shown, so "put the 1st one on the queue" means the first of THIS list."""
    st = _state()
    st["last_list"] = [h["id"] for h in rows]
    STATE.write_text(json.dumps(st))


def find(ref: str) -> dict | None:
    """'1', 'the 1st one', 'QNX' -> a stored hackathon (a number counts in the last list shown)."""
    _tables()
    ref = (ref or "").strip()
    m = re.search(r"\d+", ref)
    last = _state().get("last_list") or []
    if m and len(ref) < 14 and last and 1 <= int(m.group(0)) <= len(last):
        r = db.q("SELECT * FROM hackathons WHERE id = ?", (last[int(m.group(0)) - 1],))
        return r[0] if r else None
    if re.search(r"first|1st", ref.lower()) and last:
        r = db.q("SELECT * FROM hackathons WHERE id = ?", (last[0],))
        return r[0] if r else None
    words = [w for w in re.findall(r"[a-z0-9]+", ref.lower()) if len(w) > 2]
    for h in best(300):
        if words and all(w in h["name"].lower() for w in words):
            return h
    return None


def _add_by_link(url: str) -> dict | None:
    """A hackathon given as a link (one the radar can't read, e.g. a DoraHacks page): stored by its address and watched."""
    url = url.strip().split()[0]
    key = re.sub(r"[^a-z0-9]+", "", url.lower())[:80]
    row = db.q("SELECT * FROM hackathons WHERE key = ? OR link = ?", (key, url))
    if row:
        return row[0]
    name = ""
    try:
        t = _fetch(url, 300)
        name = re.split(r"\s[|\-–]\s|\(", t)[0].strip()[:120]
    except Exception:
        pass
    name = name or re.sub(r"[-_]+", " ", url.rstrip("/").rsplit("/", 1)[-1]).title() or url
    now = time.time()
    db.insert("hackathons", key=key, name=name, organiser="", field="", prize="", prize_usd=0, deadline="", mode="", eligibility="",
              travel="", link=url, source="added by link", score=50, first_seen=now, last_seen=now)
    return db.q("SELECT * FROM hackathons WHERE key = ?", (key,))[0]


def refresh(h: dict, say=None) -> dict:
    """Read a hackathon's OWN page and update what is stored (deadline, prize, name). A watched one is read often: if its deadline or
    prize moved, `say(text)` is told. Returns the stored row. Never invents: a date the page does not give stays empty."""
    from batsy import groq, webread

    url = h.get("link") or ""
    if not url:
        return h
    text = ""
    try:
        text = _fetch(url, 9000)
    except Exception:
        pass
    if len(text) < 600 or re.search(r"verify you are human|enable javascript|security check", text[:600], re.I):
        try:
            text = webread.render(url, wait_ms=5000, scrolls=1, limit=9000) or text
        except Exception:
            log.exception("hackathons: render %s", url)
    if len(text) < 300 or re.search(r"confirm you are human|verify you are human|not a bot", text[:600], re.I):
        return h  # a bot check or nothing readable: left as it is
    today = dt.date.today()
    rel = re.search(r"(?i)\b(?:close|closes|closing|ends?|deadline)\s+(?:in\s+)?(\d{1,3})\s+days?(?:\s+to\s+go|\s+left)?", text)  # "Close 19 days to go" (Kaggle)
    fallback = (today + dt.timedelta(days=int(rel.group(1)))).isoformat() if rel else ""
    ask = (f"Today is {today.isoformat()}. From this hackathon / competition page, give ONLY a JSON object "
           '{"name": "", "deadline": "YYYY-MM-DD or empty", "prize": "", "closed": false}. '
           "deadline = the last day to submit / register. If the page says '19 days to go' or 'closes in 19 days', count from today. "
           "If the page gives no deadline, leave it empty: never guess.\n\nPAGE:\n" + text[:7000])
    try:
        out, _ = groq.chat([{"role": "user", "content": ask}], max_tokens=200)
        info = _json_list("[" + (re.search(r"\{.*\}", out or "", re.S) or [""])[0] + "]")[0]
    except Exception:
        log.warning("hackathons: the model could not read %s; using the page's own countdown if it has one", url)
        info = {}
    new_dl = str(info.get("deadline") or "")[:10] or fallback
    try:
        dt.date.fromisoformat(new_dl)
    except ValueError:
        new_dl = ""
    new_prize = str(info.get("prize") or "")[:120]
    notes = []
    try:  # a countdown ("19 days to go") rounds: a one-day wobble is not a change
        if new_dl and h.get("deadline") and abs((dt.date.fromisoformat(new_dl) - dt.date.fromisoformat(h["deadline"][:10])).days) <= 1 and not info.get("deadline"):
            new_dl = h["deadline"][:10]
    except ValueError:
        pass
    if new_dl and new_dl != (h.get("deadline") or ""):
        if h.get("deadline"):
            notes.append(f"deadline now {dmy(new_dl)} (was {dmy(h['deadline'])})")
        db.run("UPDATE hackathons SET deadline = ? WHERE id = ?", (new_dl, h["id"]))
    if new_prize and new_prize != (h.get("prize") or ""):
        if h.get("prize"):
            notes.append(f"prize now {new_prize} (was {h['prize']})")
        db.run("UPDATE hackathons SET prize = ? WHERE id = ?", (new_prize, h["id"]))
    if info.get("closed") is True:
        notes.append("the page says it is closed")
    db.run("UPDATE hackathons SET last_seen = ? WHERE id = ?", (time.time(), h["id"]))
    if notes and say:
        say(f"Changed on {h['name']}: " + "; ".join(notes) + (f"\n{url}" if url else ""))
    return db.q("SELECT * FROM hackathons WHERE id = ?", (h["id"],))[0]


def watch_refresh(app) -> None:
    """Every watched hackathon's own page is read again (about every 6 hours), and the group hears of a change."""
    from batsy.shop import whatsapp

    for h in queued():
        try:
            refresh(h, say=lambda t: whatsapp.say(app, t, group=prefs().get("group", "")))
        except Exception:
            log.exception("hackathons: watch %s", h.get("name"))


def queue(ref: str, on: bool = True) -> str:
    m = re.search(r"https?://\S+", ref or "")
    h = _add_by_link(m.group(0)) if (m and on) else find(ref)
    if not h:
        return "I couldn't tell which one. Say its number from the last list, or its name."
    db.run("UPDATE hackathons SET queued = ? WHERE id = ?", (time.time() if on else None, h["id"]))
    if on:  # read its own page now: the deadline and prize come from there (never guessed)
        try:
            h = refresh(h)
        except Exception:
            log.exception("hackathons: first read")
    _note(prefs())
    if not on:
        return f"No longer watching: {h['name']}"
    return (f"Watching: {h['name']}" + (f"\nDeadline: {dmy(h['deadline'])}" if h.get("deadline") else "\nDeadline: I couldn't read one from the page yet, I'll try again") +
            (f"\nPrize: {h['prize']}" if h.get("prize") else "") + (f"\n{h['link']}" if h.get("link") else "") +
            "\nI read its page every few hours and tell the group here if the deadline or prize changes, and I remind in its last 3 days.")


def queued() -> list[dict]:
    _tables()
    return db.q("SELECT * FROM hackathons WHERE queued IS NOT NULL ORDER BY CASE WHEN deadline = '' THEN '9999' ELSE deadline END")


def reminders(app) -> None:
    """A watched hackathon whose deadline is in 3 days or less: say so in the group, once a day."""
    from batsy.shop import whatsapp

    today = dt.date.today()
    for h in queued():
        try:
            left = (dt.date.fromisoformat(h["deadline"][:10]) - today).days
        except ValueError:
            continue
        if 0 <= left <= 3:
            whatsapp.say(app, f"Watched hackathon closing {'today' if left == 0 else 'in ' + str(left) + ' day' + ('s' if left > 1 else '')}: "
                              f"{h['name']}, deadline {dmy(h['deadline'])}.\n{h['link']}".strip(), group=prefs().get("group", ""))


def line(h: dict) -> str:
    head = h["name"] + (f" ({h['organiser']})" if h.get("organiser") else "")
    extra = [x for x in (h.get("prize") and f"prize {h['prize']}", h.get("deadline") and f"deadline {dmy(h['deadline'])}",
                         h.get("mode"), h.get("travel")) if x]
    return head + (" - " + ", ".join(extra) if extra else "") + (f"\n{h['link']}" if h.get("link") else "")


def balanced(n: int, only_unposted: bool = False) -> list[dict]:
    """The best few, but spread over the fields wanted (hardware, blockchain, AI) instead of ten AI hackathons."""
    pool = best(60, only_unposted)
    groups = [r"hardware|robot|space|iot|drone|rocket|aero|autonom|embedded|electronics", r"blockchain|web3|crypto|ethereum|solana|defi", r"\bai\b|machine learning|agent|llm"]
    out: list[dict] = []
    per = max(1, n // 3)
    for g in groups:
        for h in pool:
            if h not in out and re.search(g, f"{h['field']} {h['name']}".lower()) and sum(1 for o in out if re.search(g, f"{o['field']} {o['name']}".lower())) < per:
                out.append(h)
    for h in pool:
        if len(out) >= n:
            break
        if h not in out:
            out.append(h)
    return sorted(out[:n], key=lambda h: -h["score"])


def digest(app, post: bool = True) -> str:
    p = prefs()
    top = balanced(p["top"], only_unposted=True) or balanced(p["top"])
    if not top:
        return "No hackathons stored yet. Run a check first."
    remember(top)
    msg = "Hackathons worth a look today:\n\n" + "\n\n".join(f"{i}. {line(h)}" for i, h in enumerate(top, 1))
    if post:
        from batsy.shop import whatsapp

        if whatsapp.say(app, msg, group=p.get("group", "")):
            for h in top:
                db.run("UPDATE hackathons SET posted = ? WHERE id = ?", (time.time(), h["id"]))
        else:
            return msg + "\n(Could not post to the group.)"
    return msg


def _md(h: dict) -> str:
    return (f"- **{h['name']}** ({h['organiser'] or '?'}): {h['field'] or '?'}; prize {h['prize'] or '?'}; deadline "
            f"{dmy(h['deadline']) if h['deadline'] else '?'}; {h['mode'] or '?'}; {h['travel'] or 'travel not stated'}; {h['link']}")


def _note(p: dict) -> None:
    """The brain (Obsidian vault, synced to GitHub like the DreamForge notes): how the radar works, what it is watching,
    what it found today. Rewritten after every check and every change to the watch list or settings."""
    try:
        from batsy import vault

        if not vault.enabled():
            return
        day = dt.date.today().isoformat()
        base = vault.path("areas") / "Hackathons"
        radar = (vault.frontmatter(type="hackathon-radar", updated=day) +
                 "\n# Hackathon radar\n\nBatsy reads the sources below every morning between 5 and 7 AM, keeps the best hackathons "
                 f"(interests: {', '.join(p['interests'])}; minimum prize ${p['min_prize_usd']:.0f}; {p['audience']}; "
                 f"{p['regions']}) and posts {p['top']} in the World's Finest WhatsApp group at {p['digest_hour']} AM. Dates are written DD-MM-YYYY. "
                 "Ask her in World's Finest or privately: 'check hackathons now', 'anything in person', 'put the 1st one on que' "
                 "(the watch list), 'add source Name | https://address'.\n\n## Best right now\n\n" +
                 "\n".join(_md(h) for h in balanced(15)) + "\n\n## Sources\n\n" +
                 "\n".join(f"- {n}: {u}" for n, u in p["sources"].items()) + "\n\nSee [[Watch list]].\n")
        watch = (vault.frontmatter(type="hackathon-watch", updated=day) + "\n# Hackathon watch list\n\nWhat looks good and is being kept an eye on: "
                 "a reminder in the group in the last 3 days before the deadline, and a note if the deadline or prize changes.\n\n" +
                 ("\n".join(_md(h) for h in queued()) or "Nothing yet.") + "\n\nSee [[Hackathon radar]].\n")
        today = (vault.frontmatter(type="hackathon-day", date=day) + f"\n# Hackathons found {day}\n\n" + "\n".join(_md(h) for h in best(40)) + "\n")
        vault.submit(vault.write, base / "Hackathon radar.md", radar)
        vault.submit(vault.write, base / "Watch list.md", watch)
        vault.submit(vault.write, base / "Days" / f"{day}.md", today)
        _facts(p)
    except Exception:
        log.exception("hackathons: brain note")


def _facts(p: dict) -> None:
    """What Batsy should simply know in every chat (her memory), once."""
    try:
        from batsy import memory_learn, memory_store

        st = memory_store.get_store()
        fact = ("Batsy runs a hackathon radar (erp_hackathons, not the tracker): checks about 25 sites every morning 5-7 AM, posts the best "
                "in World's Finest at 9 AM, has a watch list ('que'), notes in the brain under 03 Areas/Hackathons.")
        if memory_learn._dup(st, fact):
            return
        fid = st.add_fact(fact)
        with st.lock, st.db:
            st.db.execute("INSERT OR REPLACE INTO fact_meta (id, kind, sure, src, t) VALUES (?,?,?,?,?)",
                          (fid, "fact", 0.9, "hackathon radar", time.time()))
    except Exception:
        log.debug("hackathons: fact", exc_info=True)


def _state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def start(app) -> None:
    def loop():
        time.sleep(240)
        while True:
            time.sleep(120)
            try:
                p, st, lt = prefs(), _state(), time.localtime()
                if time.time() - st.get("watched", 0) > 6 * 3600:  # the watch list's own pages, about every 6 hours
                    st["watched"] = time.time()
                    STATE.write_text(json.dumps(st))
                    watch_refresh(app)
                    st = _state()
                today = time.strftime("%Y-%m-%d", lt)
                if lt.tm_hour in p["check_hours"] and st.get("checked") != today:
                    st["checked"] = today
                    STATE.write_text(json.dumps(st))
                    check(app)
                if lt.tm_hour >= p["digest_hour"] and st.get("digest") != today and st.get("checked") == today:
                    st["digest"] = today
                    STATE.write_text(json.dumps(st))
                    digest(app)
                    reminders(app)
            except Exception:
                log.exception("hackathons loop")

    threading.Thread(target=loop, daemon=True, name="hackathons").start()
    log.info("hackathons: check %s AM, digest %s AM", "-".join(str(h) for h in prefs()["check_hours"]), prefs()["digest_hour"])
