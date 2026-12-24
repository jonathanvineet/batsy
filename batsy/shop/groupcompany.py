"""A general WhatsApp group = a client company. Its name is "<company>-dreamforge"; Batsy keeps that company as a customer and
writes what she has read in the group under its notes (between two markers, so notes you wrote yourself are never touched)."""
import logging
import re
import threading
import time

log = logging.getLogger("batsy.shop.groupcompany")
BEGIN, END = "[group notes: Batsy keeps this part up to date]", "[end group notes]"
_last: dict[str, float] = {}
_lock = threading.Lock()


def company_name(grp: dict) -> str:
    """'stanchem-dreamforge' -> 'StanChem' (the project name if one is set), 'Acme Foods - DreamForge' -> 'Acme Foods'."""
    if grp.get("project"):
        return grp["project"]
    n = re.sub(r"[\s_-]*dream\s*forge[\s_-]*", " ", str(grp.get("name") or grp.get("slug") or ""), flags=re.I).strip(" -_")
    return n if (n != n.lower() and n != n.upper()) else n.title()


def _notes(grp: dict) -> str:
    from batsy.shop import clientproject, whatsapp

    slug = grp["slug"]
    bits = [f"WhatsApp group: {grp.get('name') or slug} (Batsy is in it for general help and information)."]
    try:
        about = (whatsapp.GROUP_DIR / grp["about"]).read_text() if grp.get("about") else ""
        if "## What this group is" in about:   # the part you wrote about the group itself
            para = about.split("## What this group is", 1)[1].split("\n## ")[0].strip()
            bits.append(para[:600])
    except OSError:
        pass
    brief = clientproject.brief(slug) if grp.get("project") else ""
    if brief:
        bits.append("What the project is (shared brief):\n" + brief[:900])
    reqs = clientproject.log_text(slug, 6) if grp.get("project") else ""
    if reqs:
        bits.append("Latest requests and decisions:\n" + reqs[:600])
    g = whatsapp._mem_load(slug)
    talk = g.get("talk", [])[-5:]
    if talk:
        bits.append("Recent talk:\n" + "\n".join(f"- {t['who']}: {t['q'][:140]}" for t in talk if t.get("q")))
    docs = [d["title"] for d in g.get("docs", [])] + clientproject.docs_list(slug)
    if docs:
        bits.append("Documents read: " + ", ".join(dict.fromkeys(docs))[:300])
    bits.append("Updated " + time.strftime("%d %b %Y %H:%M"))
    return "\n\n".join(bits)


def sync(grp: dict) -> str:
    """Make sure the company is a customer and its group notes are current. Returns the company name."""
    from batsy.shop import db

    name = company_name(grp)
    block = f"{BEGIN}\n{_notes(grp)}\n{END}"
    row = db.one("SELECT * FROM customers WHERE lower(name) = ?", (name.lower(),))
    if not row:
        db.run("INSERT INTO customers (name, notes, created) VALUES (?, ?, ?)", (name, block, time.time()))
        log.info("groupcompany: %s is a customer now (group %s)", name, grp.get("name"))
        return name
    old = row["notes"] or ""
    if BEGIN in old and END in old:
        new = old[:old.index(BEGIN)] + block + old[old.index(END) + len(END):]
    else:
        new = (old.rstrip() + "\n\n" if old.strip() else "") + block
    db.run("UPDATE customers SET notes = ? WHERE id = ?", (new, row["id"]))
    return name


def touch(slug: str) -> None:
    """After a message in a group: refresh its company notes at most every 10 minutes, off the message's path."""
    from batsy.shop import whatsapp

    grp = next((g for g in whatsapp.groups().values() if g["slug"] == slug and g["mode"] == "general"), None)
    if not grp or time.time() - _last.get(slug, 0) < 600:
        return
    _last[slug] = time.time()

    def run():
        with _lock:
            try:
                sync(grp)
            except Exception:
                log.exception("groupcompany: %s", slug)
    threading.Thread(target=run, daemon=True).start()
