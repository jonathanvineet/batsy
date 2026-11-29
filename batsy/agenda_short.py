"""To-dos in a few words, for the cockpit: "Workshop 4: protocol building and submission clinic (QoreChain Developer
Fest)" -> "QoreChain dev fest workshop 4", with the day and time it's on ("Tue 6 PM"; the time from the tracked
thing's timeline when the to-do has none of its own).
"""
import datetime as dt
import re

SHORTER = {"developer": "dev", "development": "dev", "festival": "fest", "programme": "prog", "program": "prog",
           "international": "intl", "conference": "conf", "registration": "reg", "registrations": "reg",
           "submission": "submission", "announced": "", "for projects": "", "(ist)": "", "ist": ""}
FILLER = {"the", "a", "an", "of", "for", "and", "to", "on", "in", "with", "your", "my", "our", "is", "be", "will",
          "projects", "project"}


def _tidy(words: str, n: int = 4) -> str:
    w = [x for x in re.findall(r"[\w'&+-]+", words) if x.lower() not in FILLER]
    w = [SHORTER.get(x.lower(), x) for x in w]
    return " ".join([x for x in w if x][:n])


def _main(text: str) -> str:
    if ":" in text:
        left, right = (x.strip() for x in text.split(":", 1))
        # "Workshop 4: protocol building…" -> "workshop 4"; "Round 2: shortlist announced" -> "R2 shortlist"
        if re.search(r"\d", left) and len(left.split()) <= 3:
            r = re.match(r"round\s*(\d+)", left, re.I)
            return (f"R{r.group(1)} " + _tidy(right, 2)) if r else left
        text = right
    return _tidy(text, 4)


def _who(src: str) -> str:
    m = re.match(r"email from (.+)", src, re.I)
    if m:
        return m.group(1).split()[0]
    words = [SHORTER.get(w.lower(), w) for w in src.split()]
    return " ".join([words[0], *(w.lower() for w in words[1:] if w)][:3])


def _time_for(src: str, main: str, day: dt.date) -> str:
    """The tracked thing's own time for that step that day (the to-do only has the day)."""
    try:
        from rapidfuzz import fuzz

        from batsy import tracker

        t = next((x for x in tracker.active() if x["name"].lower() == src.lower()), None)
        for x in (t or {}).get("timeline", []):
            if x["when"][:10] == day.isoformat() and len(x["when"]) > 10 and \
                    fuzz.partial_ratio(main.lower(), x["what"].lower()) >= 60:
                return x["when"][11:16]
    except Exception:
        pass
    return ""


def when_label(day: dt.date, hm: str = "") -> str:
    k = (day - dt.date.today()).days
    d = "today" if k == 0 else "tomorrow" if k == 1 else day.strftime("%a") if k < 7 else day.strftime("%a %-d %b")
    if hm:
        h, m = map(int, hm.split(":"))
        d += " " + (f"{(h % 12) or 12}" + (f":{m:02d}" if m else "") + (" AM" if h < 12 else " PM"))
    return d


def item(text: str, day: dt.date) -> dict:
    src = ""
    m = re.search(r"\s*\(([^)]*)\)\s*$", text)
    body = text
    if m:
        src, body = m.group(1), text[:m.start()]
    body = re.sub(r"\s*\((?:IST|ist)\)", "", body)
    hm = ""
    tm = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", body, re.I)
    if tm:
        h = int(tm.group(1)) % 12 + (12 if tm.group(3).lower() == "pm" else 0)
        hm = f"{h:02d}:{int(tm.group(2) or 0):02d}"
        body = body[:tm.start()] + body[tm.end():]
    main = _main(re.sub(r",?\s*due\b.*$", "", body).strip(" ,.-"))
    main = main[:1].lower() + main[1:] if src and not re.match(r"[A-Z]\d", main) else main  # keep "R2"
    short = (f"{_who(src)} · {main}" if src else main[:1].upper() + main[1:]).strip(" ·")
    hm = hm or (_time_for(src, body, day) if src else "")
    return {"text": short, "full": text, "when": when_label(day, hm), "at": f"{day.isoformat()} {hm or '99:99'}"}
