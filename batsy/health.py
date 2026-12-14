"""Is Batsy well? One honest report, by itself every morning and whenever you ask ("how are you", the app's Brain screen).

Each check is ok / warn / bad with a sentence. Nothing here changes anything: it only reads (the printer included).
"""
import json
import re
import shutil
import time
from pathlib import Path

from batsy.config import DATA_DIR

LOG = DATA_DIR / "batsy.log"


def _tail(path: Path, n: int = 4000) -> list[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 700_000))
            return f.read().decode("utf-8", "replace").splitlines()[-n:]
    except OSError:
        return []


def _c(name: str, level: str, text: str) -> dict:
    return {"name": name, "level": level, "text": text}


def report(app=None) -> dict:
    out = []
    now = time.time()
    # disk
    du = shutil.disk_usage(str(Path.home()))
    free = du.free / 1e9
    out.append(_c("Disk", "bad" if free < 5 else "warn" if free < 15 else "ok", f"{free:.0f} GB free"))
    # backups
    try:
        b = json.loads((DATA_DIR / "backup_status.json").read_text())
        age_h = (now - b["t"]) / 3600
        bad = [k for k, v in b.get("repos", {}).items() if v != "ok"] + list(b.get("damaged") or [])
        out.append(_c("Backups", "bad" if bad else "warn" if age_h > 30 else "ok",
                      f"{'problem: ' + ', '.join(bad)[:80] if bad else 'both copies fine'}; last check {age_h:.0f} h ago"))
    except (OSError, ValueError, KeyError):
        out.append(_c("Backups", "warn", "no backup record yet"))
    # errors in the log
    lines = _tail(LOG)
    cutoff = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 2 * 3600))
    errs = [l for l in lines if " ERROR " in l and l[:19] >= cutoff]   # the last six hours: an old, fixed error isn't news
    kinds: dict[str, int] = {}
    for l in errs:
        m = re.search(r"ERROR (\S+?):\s*(.{0,60})", l)
        kinds[(m.group(1) + ": " + m.group(2)) if m else "?"] = kinds.get((m.group(1) + ": " + m.group(2)) if m else "?", 0) + 1
    top = sorted(kinds.items(), key=lambda kv: -kv[1])[:2]
    out.append(_c("Errors", "bad" if len(errs) > 40 else "warn" if errs else "ok",
                  f"{len(errs)} in the last 2 hours" + (": " + "; ".join(f"{k} ×{n}" for k, n in top) if top else "")))
    # speed (how long requests take)
    secs = [float(m.group(2)) for l in lines if (m := re.search(r"request '.*' -> (\w+) in ([\d.]+)s", l))]
    if secs:
        secs.sort()
        p50, p90 = secs[len(secs) // 2], secs[int(len(secs) * 0.9)]
        out.append(_c("Speed", "warn" if p50 > 5 else "ok", f"half of requests under {p50:.1f} s, nine in ten under {p90:.1f} s ({len(secs)} seen)"))
    # brain
    try:
        from batsy import groq

        resting = [m for m, t in groq._down.items() if t > now]
        out.append(_c("Brain", "warn" if resting or not groq.ready() else "ok",
                      "all Groq models available" if not resting and groq.ready() else
                      f"resting: {', '.join(m.split('/')[-1] for m in resting) or 'none'}" + ("" if groq.ready() else " (offline: the HP answers)")))
    except Exception:
        pass
    # memory and learning
    try:
        from batsy import audit
        from batsy.memory_store import get_store

        n = len(get_store().all_facts())
        a = audit.summary(1.0)
        out.append(_c("Memory", "warn" if n == 0 else "ok", f"{n} facts known about you"))
        out.append(_c("Actions", "warn" if a["failed"] > 3 else "ok", f"{a['actions']} done in the last day, {a['failed']} failed"))
        c = audit.candidates_count()
        out.append(_c("Learning", "ok", f"{c} mistake{'s' if c != 1 else ''} saved as future tests"))
    except Exception:
        pass
    # alerts
    try:
        from batsy import alerts

        out.append(_c("Alerts", "ok", f"{alerts.stats['spoken']} spoken, {alerts.stats['held']} repeats held back, {alerts.stats['night']} kept for the morning"))
    except Exception:
        pass
    # printer (read only)
    try:
        ps = json.loads((DATA_DIR / "print_status.json").read_text())
        age = now - float(ps.get("t") or 0)
        out.append(_c("Printer", "bad" if ps.get("state") == "printing" and age > 120 else "ok",
                      f"{ps.get('state')}" + (f": {ps.get('job')}" if ps.get("job") else "") + (f", status {age:.0f} s old" if age > 30 else "")))
    except (OSError, ValueError):
        pass
    rank = {"bad": 2, "warn": 1, "ok": 0}
    worst = max((rank[c["level"]] for c in out), default=0)
    return {"t": int(now), "level": ["ok", "warn", "bad"][worst], "checks": out}


def say(app=None) -> str:
    r = report(app)
    bad = [c for c in r["checks"] if c["level"] != "ok"]
    if not bad:
        return "I'm well: everything checks out."
    return "Mostly well, but: " + "; ".join(f"{c['name'].lower()}: {c['text']}" for c in bad[:3]) + "."


def start(app) -> None:
    """Each morning (first look after 8:00): say what's wrong, if anything, and what was held back overnight. Quiet when all is well."""
    import threading

    mark = DATA_DIR / "health_last_day"

    def loop():
        while True:
            time.sleep(10 * 60)
            try:
                today = time.strftime("%Y-%m-%d")
                if time.localtime().tm_hour < 8 or (mark.exists() and mark.read_text() == today):
                    continue
                if not app.attended():
                    continue
                mark.write_text(today)
                from batsy import alerts

                night = alerts.held_since(time.time() - 11 * 3600)
                bits = []
                r = report(app)
                if r["level"] != "ok":
                    bits.append(say(app))
                if night:
                    bits.append(f"{len(night)} thing{'s' if len(night) != 1 else ''} came up overnight that I kept quiet: " + "; ".join(n["text"] for n in night[:3]) + ".")
                if bits:
                    app.announce("Good morning. " + " ".join(bits), force=True)
            except Exception:
                pass

    threading.Thread(target=loop, daemon=True, name="health").start()
