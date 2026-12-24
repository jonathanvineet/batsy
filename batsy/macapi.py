"""The Mac app's link to Batsy (mac/ in this repo): Batsy's eyes, ears and hands on the Mac.

Batsy lives on the Fedora laptop, but Jonathan mostly works on his Mac. Without this Batsy was blind there: "this
error" meant nothing, "what's on my screen" read the laptop, and the camera thought he was away while he sat at the
Mac. The Mac app (a menu bar app) fixes that, all over Tailscale, on the hub's port (8765):

  GET  /api/mac/wait?timeout=25   long poll: what Batsy wants the Mac to do (screenshot, notify, clipboard, open,
                                  say, confirm, watch...). Also how Batsy knows the Mac app is running.
  POST /api/mac/context           what's on the Mac right now: {app, title, url, text (on-device OCR), idle}. Text
                                  only, read by the Mac itself (Apple's Vision): no picture leaves it for this.
  POST /api/mac/ask               {text, image (base64 JPEG/PNG)?, kind?: screen|region|window|clipboard|photo|file,
                                   path?, speak?: bool} -> {say}. Typed (or attached) on the Mac.
  POST /api/mac/voice?speak=0|1   raw audio (the fn key held down): transcribed here, answered like a request
  POST /api/mac/presence          {here}: the iPhone left the Mac / came back (phonenear.py: away, screens dark / on)
  POST /api/mac/listening         {on} / {level} / {} (let go) / {cancel}: the talk key on the Mac, mirrored on the overlay
  POST /api/mac/upload?name=&to=  raw file body. to=inbox: arrives like a Taildrop file. to=ask: kept for a question
  POST /api/mac/shot?id=          raw JPEG: the answer to a "shot" command
  POST /api/mac/answer            {cid: int | "app", yes: bool}: Yes / No on a notification
  POST /api/mac/event             {kind: "watch", id, label, text}: something the Mac was watching for happened

Several computers at once: each app says which it is (X-Batsy-Device: mac | windows, X-Batsy-Name: "Mac" /
"Windows PC"). Commands go to the one he's using right now (the freshest key or mouse), or to the one he named.

Who may: you only, by the same rules as the website (the laptop's own Tailscale login: the Mac), or the phone token.
"""
import base64
import datetime as dt
import json
import logging
import re
import threading
import time
from pathlib import Path

from batsy.config import DATA_DIR, WORKSPACE

log = logging.getLogger("batsy.mac")
SHOTS = WORKSPACE / ".vision"
ASKED = WORKSPACE / ".mac"             # files attached to a question from the Mac (kept a day)
INBOX = Path.home() / "Batsy" / "inbox"
ACTIVITY = DATA_DIR / "mac_activity.json"
ONLINE_FOR = 45                        # seconds since the last poll: the app is running
ACTIVE_FOR = 150                       # seconds since the last key / mouse on the Mac: he's at it

DEVICES: dict[str, dict] = {}         # "mac" / "windows" -> {seen, ctx, ctx_t, version, name}
_cmds: list[dict] = []
_cond = threading.Condition()
_shots: dict[str, dict] = {}
_watches: dict[str, dict] = {}
_n = [0]
ASKING: list = [None]                  # the computer the request being answered came from (during it)
_act_lock = threading.Lock()


# --- what Batsy knows about his computers ------------------------------------------------------------------------------
NAMES = {"mac": "Mac", "windows": "Windows PC"}
PC_WORDS = re.compile(r"\b(windows (?:pc|computer|machine|laptop|desktop)|my pc|the pc|pc|desktop|gaming (?:pc|rig))\b", re.I)
MAC_ONLY = re.compile(r"\b(mac|macbook|mac book|imac)\b", re.I)


def _dev(d: str | None) -> dict:
    return DEVICES.setdefault(d or "mac", {"seen": 0.0, "ctx": None, "ctx_t": 0.0, "version": "",
                                           "name": NAMES.get(d or "mac", (d or "mac").title())})


def _up(d: str) -> bool:
    return d in DEVICES and time.time() - DEVICES[d]["seen"] < ONLINE_FOR


def _idle(d: str) -> float | None:
    st = DEVICES.get(d)
    if not st or not st["ctx"] or not _up(d):
        return None
    return float(st["ctx"].get("idle") or 0) + (time.time() - st["ctx_t"])


def devices() -> list[str]:
    """The computers whose app is running, the one he's using first."""
    up = [d for d in DEVICES if _up(d)]
    return sorted(up, key=lambda d: (_idle(d) if _idle(d) is not None else 1e9, -DEVICES[d]["seen"]))


def pick(text: str = "") -> str | None:
    """Which computer a request means: the one he named ("my PC", "my Mac"), else the one he's using."""
    up = devices()
    if not up:
        return None
    if text and PC_WORDS.search(text) and "windows" in up:
        return "windows"
    if text and MAC_ONLY.search(text) and "mac" in up:
        return "mac"
    if ASKING[0] in up:  # asked on the PC: "my screen", "copy that here" mean the PC
        return ASKING[0]
    return up[0]


def name(d: str | None = None) -> str:
    """ "Mac" / "Windows PC": what to call it out loud."""
    d = d or pick()
    return _dev(d)["name"] if d else "computer"


def ctx(d: str | None = None) -> dict:
    d = d or pick()
    return (DEVICES.get(d) or {}).get("ctx") or {} if d else {}


def online(d: str | None = None) -> bool:
    return _up(d) if d else bool(devices())


def idle_s(d: str | None = None) -> float | None:
    d = d or pick()
    return _idle(d) if d else None


def active(within: float = ACTIVE_FOR) -> bool:
    """He's using one of his computers right now (a key or the mouse in the last couple of minutes)."""
    return any((_idle(d) if _idle(d) is not None else 1e9) < within for d in devices())


def lines(full: bool = False) -> list[str]:
    """For world.block (short) and context.full (full): what's on his computers, so "this error" means something."""
    out: list[str] = []
    for d in devices():
        out += _lines(d, full)
    return out


def _lines(d: str, full: bool) -> list[str]:
    st = DEVICES[d]
    c, nm = st["ctx"], st["name"]
    if not c:
        return []
    age = time.time() - st["ctx_t"]
    if age > 600:
        return []
    i = _idle(d) or 0
    where = c.get("app") or "?"
    if c.get("title"):
        where += f" — {c['title'][:120]}"
    if c.get("url"):
        where += f" ({c['url'][:160]})"
    who = f"Jonathan is at his {nm}" if i < ACTIVE_FOR else f"His {nm} is idle ({round(i / 60)} min)"
    out = [f"{who}. On its screen ({_ago(age)}): {where}."]
    text = " ".join((c.get("text") or "").split())
    if text:
        n = 2500 if full else 700
        out.append(f"Text on the {nm}'s screen (read on the {nm}; \"this\"/\"the error\" probably means this): "
                   f"{text[:n]}{'…' if len(text) > n else ''}")
    if full:
        today = activity_today(d)
        if today:
            out.append(f"{nm} today: " + ", ".join(f"{a} {_dur(s)}" for a, s in today[:6]) + ".")
    return out


def _ago(s: float) -> str:
    return "just now" if s < 20 else f"{round(s)} s ago" if s < 90 else f"{round(s / 60)} min ago"


def _dur(s: float) -> str:
    m = round(s / 60)
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"


# --- time on the Mac, per app (today) -------------------------------------------------------------------------------------
def _act_load() -> dict:
    day = dt.date.today().isoformat()
    try:
        d = json.loads(ACTIVITY.read_text())
        if d.get("day") != day:
            return {"day": day, "devs": {}}
        if "apps" in d:  # (the first version: the Mac only)
            d = {"day": day, "devs": {"mac": d["apps"]}}
        return d
    except (OSError, ValueError):
        return {"day": day, "devs": {}}


def _act_add(d_id: str, app_name: str, secs: float) -> None:
    if not app_name or secs <= 0:
        return
    with _act_lock:
        d = _act_load()
        apps = d["devs"].setdefault(d_id, {})
        apps[app_name] = apps.get(app_name, 0) + secs
        try:
            ACTIVITY.write_text(json.dumps(d))
        except OSError:
            pass


def activity_today(d: str | None = None) -> list[tuple[str, float]]:
    d = d or pick() or "mac"
    return sorted(_act_load()["devs"].get(d, {}).items(), key=lambda kv: -kv[1])


_vault_t: dict[str, float] = {}


def _to_vault(d: str) -> None:
    """Today's time on each computer, in today's daily note (a block of its own, rewritten every 15 minutes)."""
    if time.time() - _vault_t.get(d, 0) < 900:
        return
    _vault_t[d] = time.time()
    today = [(a, s) for a, s in activity_today(d) if s >= 120]
    if not today:
        return
    nm = name(d)

    def write():
        try:
            from batsy import vault

            p = vault.daily(vault.today())
            vault.set_block(p, d, "\n".join(f"- {a}: {_dur(s)}" for a, s in today[:10]), f"On the {nm}")
        except Exception as e:
            log.debug("%s vault: %s", d, e)

    threading.Thread(target=write, daemon=True, name="mac-vault").start()


def forget() -> str:
    """Wipe everything Batsy kept from watching his computers' screens: what's on screen now (app, title, page,
    OCR text), time per app, the "On the Mac" / "On the Windows PC" blocks in the daily notes, screenshots and
    pictures sent with questions, and pending screen watches. The apps keep running; new data starts from zero."""
    import shutil

    done = []
    for st in DEVICES.values():
        st["ctx"], st["ctx_t"] = None, 0.0
    n_w = len(_watches)
    _watches.clear()
    _shots.clear()
    _vault_t.clear()
    with _act_lock:
        try:
            ACTIVITY.unlink()
            done.append("time per app")
        except FileNotFoundError:
            pass
        except OSError as e:
            log.warning("forget: %s: %s", ACTIVITY, e)
    files = 0
    for folder in (SHOTS, ASKED):
        if folder.is_dir():
            files += sum(1 for p in folder.rglob("*") if p.is_file())
            shutil.rmtree(folder, ignore_errors=True)
    if files:
        done.append(f"{files} screenshot{'s' if files != 1 else ''} and attachments")
    notes = 0
    try:
        from batsy import vault

        names = set(NAMES) | set(DEVICES)
        heads = {f"## On the {nm}" for nm in NAMES.values()} | {f"## On the {st.get('name')}" for st in DEVICES.values()}
        for p in (vault.ROOT / vault.DIRS["daily"]).rglob("*.md"):
            text = vault.read(p)
            new = vault.BLOCK.sub(lambda m: "" if m.group("name") in names else m.group(0), text)
            if new == text:
                continue
            lines = new.splitlines()
            kept = []
            for i, ln in enumerate(lines):  # its heading too, when nothing is left under it
                nxt = next((x for x in lines[i + 1:] if x.strip()), "")
                if ln.strip() in heads and (not nxt or nxt.startswith("#")):
                    continue
                kept.append(ln)
            vault.write(p, re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).rstrip("\n") + "\n")
            notes += 1
    except Exception as e:
        log.warning("forget: daily notes: %s", e)
    if notes:
        done.append(f"the computer-time part of {notes} daily note{'s' if notes != 1 else ''}")
    if n_w:
        done.append(f"{n_w} screen watch{'es' if n_w != 1 else ''}")
    done.insert(0, "what's on your screens")
    log.info("forget: wiped %s", ", ".join(done))
    return "Wiped " + ", ".join(done) + "."


# --- telling the Mac to do things -----------------------------------------------------------------------------------------
def send(kind: str, to: str | None = None, **data) -> bool:
    """Queue a command for one computer (`to`, else the one he's using). False when no app is running."""
    to = to or pick()
    if not to or not _up(to):
        return False
    with _cond:
        _n[0] += 1
        _cmds.append({"id": str(_n[0]), "kind": kind, "t": time.time(), "to": to, **data})
        del _cmds[:-30]
        _cond.notify_all()
    return True


def notify(title: str, body: str, url: str = "", to: str | None = None) -> bool:
    return send("notify", to, title=title, body=body, url=url)


def confirm(cid, question: str) -> bool:
    """Yes / No buttons on every computer that's on (whichever he answers on wins)."""
    return any([send("confirm", d, cid=cid, question=question) for d in devices()])


def grab(out: Path, timeout: float = 10, to: str | None = None) -> str | None:
    """A screenshot of one of his computers, saved to `out` (JPEG). Returns an error string or None."""
    to = to or pick()
    if not to:
        return "the Batsy app isn't running on the Mac or the PC (open it there)"
    with _cond:
        _n[0] += 1
        sid = f"s{_n[0]}"
    box = {"done": threading.Event(), "data": None}
    _shots[sid] = box
    send("shot", to, sid=sid)
    ok = box["done"].wait(timeout)
    _shots.pop(sid, None)
    if not ok or not box["data"]:
        return (f"the {name(to)} didn't send its screen"
                + (" (is Screen Recording allowed for Batsy in System Settings?)" if to == "mac" else ""))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(box["data"])
    return None


def watch(text: str, label: str = "", gone: bool = False, to: str | None = None) -> str:
    """Watch a computer's screen (there, by its own OCR, every few seconds) until `text` shows up (or goes away)."""
    to = to or pick()
    wid = f"w{int(time.time())}"
    _watches[wid] = {"text": text, "label": label or text, "gone": gone, "t": time.time(), "to": to}
    if not to or not send("watch", to, wid=wid, text=text, gone=gone):
        _watches.pop(wid, None)
        return "The Batsy app isn't running on the Mac or the PC, so I can't watch its screen."
    return f"Watching your {name(to)}'s screen. I'll tell you when {'“' + text + '” goes away' if gone else '“' + text + '” shows up'}."


# --- asking from the Mac --------------------------------------------------------------------------------------------------
KIND_SAYS = {"screen": "a screenshot of the user's {nm} screen right now",
             "window": "a screenshot of the window the user is working in on their {nm}",
             "region": "the part of their {nm} screen the user just selected",
             "clipboard": "an image the user copied on their {nm}",
             "photo": "a picture the user sent from their {nm}",
             "file": "a file the user sent from their {nm}"}


def _save_image(b64: str, kind: str) -> Path | None:
    try:
        raw = base64.b64decode(b64, validate=False)
    except (ValueError, TypeError):
        return None
    if not raw:
        return None
    SHOTS.mkdir(parents=True, exist_ok=True)
    ext = ".png" if raw[:4] == b"\x89PNG" else ".jpg"
    p = SHOTS / f"mac-{kind}-{int(time.time() * 1000)}{ext}"
    p.write_bytes(raw)
    for old in SHOTS.glob("mac-*"):  # a day's worth, no more
        try:
            if time.time() - old.stat().st_mtime > 86400:
                old.unlink()
        except OSError:
            pass
    return p


def ask(hub, text: str, attach: tuple[Path, str] | None = None, speak: bool = False, dev: str = "mac") -> dict:
    """A request typed (or spoken, or attached) on the Mac or PC: handled like any other, answered as text there."""
    app = hub.app
    ASKING[0] = dev  # "this", "my screen": that computer
    text = (text or "").strip()
    if not text and attach:
        text = "What is this? Explain what matters in it." if attach[1] != "file" else "What is this file? Summarise it."
    if not text:
        return {"ok": False, "say": "Nothing to send."}
    if not attach and app.answer_pending(text):  # Batsy asked yes / no: this is the answer
        return {"ok": True, "say": "Got it."}
    said: list[str] = []
    if app.turn_lock.locked():
        app.overlay.send("status", text="Got it, right after this one.")
    app.overlay.heard(text)
    app._turn_source = "mac"

    def out(s: str) -> None:
        said.append(s)
        app.overlay.say(s)
        if speak:
            app.speaker.say(s)

    import threading as _t

    if attach is None and hub._handled_locally(text, said.append, speak=speak):
        ASKING[0] = None
        return {"ok": True, "say": " ".join(said) or "Done."}
    if attach is not None:
        app.brain.attachment = attach  # the brain looks at it first thing (local_brain._ask / brain._ask)
    old = app._reply  # what tools say themselves (Claude the expert, a reflex): to the Mac too, not only the laptop

    def reply(t, *a, **k):
        app.last_said = t
        out(t)

    app._reply = reply
    try:
        app.run_turn(text, "mac", out, _t.Event(), app.ask_from_background)
    finally:
        app._reply = old
        app.brain.attachment = None
        ASKING[0] = None
    return {"ok": True, "say": " ".join(dict.fromkeys(said)) or "Done."}


def _transcribe(app, raw: bytes, nm: str = "Mac") -> str:
    import subprocess
    import tempfile

    import numpy as np

    with tempfile.NamedTemporaryFile(suffix=".audio") as f:
        f.write(raw)
        f.flush()
        pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", f.name, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                             capture_output=True, timeout=30).stdout
    audio = np.frombuffer(pcm, dtype=np.int16)
    if audio.size < 16000 * 0.3 or app.stt is None:
        return ""
    from batsy import activity

    with activity.work(f"Your {nm}'s mic", "voice", f"Transcribing what you said on the {nm}"):
        text = app.stt.transcribe(audio, quiet=True).strip()
    if not text:
        return ""
    from batsy import context_words, lexicon
    from batsy.voice.ears import strip_wake_word

    text = context_words.correct(lexicon.fix(text, app.cfg))
    found, rest = strip_wake_word(re.sub(r"^(?:uh+|um+|hey|ok|okay)[ ,]+", "", text, flags=re.I),
                                  app.cfg.get("voice.wake_words"))
    return rest.strip(" ,") if found and rest.strip(" ,.?!") else text


# --- HTTP (called from the hub's handler in batsy/phone.py) ---------------------------------------------------------------
def _owner(h, app) -> bool:
    import secrets

    from batsy import phone, web

    got = h.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if got and secrets.compare_digest(got, phone.token()):
        return True
    p = web.person(app, h.client_address[0], False, h.headers.get("Tailscale-User-Login", ""))
    return bool(p and p.owner)


def serve(h, hub, method: str) -> bool:
    from urllib.parse import parse_qs, urlparse

    url = urlparse(h.path)
    if not url.path.startswith("/api/mac/"):
        return False
    app = hub.app
    if not _owner(h, app):
        h._send(403, {"error": "only for " + (app.cfg.get("user.name") or "Jonathan")})
        return True
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    path = url.path.removeprefix("/api/mac/")
    d = re.sub(r"[^a-z0-9_-]", "", (h.headers.get("X-Batsy-Device") or "mac").lower())[:20] or "mac"
    st = _dev(d)
    st["seen"] = time.time()
    if h.headers.get("X-Batsy-Name"):
        st["name"] = h.headers["X-Batsy-Name"].strip()[:30] or st["name"]
    q["_dev"] = d
    try:
        if method == "GET":
            r = _get(hub, path, q, h)
        else:
            r = _post(hub, path, q, h)
    except Exception as e:
        log.exception("mac %s %s", method, path)
        r = {"ok": False, "error": str(e)[:300], "say": f"That failed on the laptop: {str(e)[:200]}"}
    if r is not None:
        h._send(200 if r.get("error") is None else 400, r)
    return True


def _raw(h, limit: int) -> bytes:
    n = int(h.headers.get("Content-Length") or 0)
    if n > limit:
        raise ValueError(f"too big ({n // 1_000_000} MB, the most is {limit // 1_000_000} MB)")
    return h.rfile.read(n)


def _get(hub, path: str, q: dict, h) -> dict | None:
    if path == "wait":
        timeout = max(0.0, min(float(q.get("timeout", 25)), 30))
        after = q.get("after", "")
        d = q["_dev"]
        st = DEVICES[d]
        st["version"] = h.headers.get("X-Batsy-Mac", h.headers.get("X-Batsy-Version", st["version"]))
        end = time.time() + timeout
        with _cond:
            while True:
                fresh = [c for c in _cmds if c.get("to", "mac") == d and (not after or _num(c["id"]) > _num(after))]
                fresh = [c for c in fresh if time.time() - c["t"] < 120]  # (a screenshot asked 5 min ago is stale)
                if fresh or time.time() >= end:
                    break
                _cond.wait(min(5, end - time.time()))
                st["seen"] = time.time()
        return {"cmds": fresh, "last": _cmds[-1]["id"] if _cmds else after}
    if path == "state":
        d = q["_dev"]
        return {"online": True, "name": name(d), "watching": [w for w in _watches.values() if w.get("to") == d],
                "activity": activity_today(d)[:8]}
    return {"error": "no such thing"}


def _num(s: str) -> int:
    try:
        return int(s)
    except ValueError:
        return 0


def _post(hub, path: str, q: dict, h) -> dict | None:
    app = hub.app
    d = q["_dev"]  # which Mac/PC this is: set before every branch (voice used them first, and failed with a 400)
    st = DEVICES[d]
    if path == "shot":
        data = _raw(h, 25_000_000)
        box = _shots.get(q.get("id", ""))
        if box:
            box["data"] = data
            box["done"].set()
        return {"ok": bool(box)}
    if path == "presence":  # the Mac heard the iPhone leave or come back (batsy/phonenear.py)
        from batsy import phonenear

        body = h._body()
        return phonenear.update(app, bool(body.get("here")), d)
    if path == "listening":  # the talk key is down on the Mac: the laptop's overlay shows it's listening too
        body = h._body()
        busy = app.turn_lock.locked()
        if body.get("level") is not None:
            if not busy:
                app.overlay.level(max(0.0, min(1.0, float(body.get("level") or 0))))
        elif body.get("on"):
            if not busy:
                app.overlay.listen(fresh=True)
                app.overlay.send("status", text=f"Listening on your {st['name']}…")
        elif body.get("cancel") and not busy:
            app.overlay.hide()
        elif not busy:
            app.overlay.think()  # let go: what was said is on its way here
        return {"ok": True}
    if path == "voice":
        raw = _raw(h, 20_000_000)
        text = _transcribe(app, raw, st["name"])
        log.info("mac mic: %r", text)
        if not text:
            if not app.turn_lock.locked():
                app.overlay.hide()
            return {"ok": True, "heard": "", "say": "I didn't catch that."}
        app.speaker.unhush()
        r = ask(hub, text, speak=q.get("speak") == "1", dev=d)
        return {"ok": True, "heard": text, "say": r.get("say", "")}
    if path == "upload":
        name = re.sub(r"[/\\\x00]", "_", q.get("name", "") or f"from-mac-{int(time.time())}").strip(". ") or "file"
        data = _raw(h, 500_000_000)
        box = getattr(app, "inbox", None)
        # to=inbox: into Taildrop's staging folder, so it's filed under you and announced like any file you send
        to = (box.staging if box is not None else INBOX) if q.get("to", "inbox") == "inbox" else ASKED
        to.mkdir(parents=True, exist_ok=True)
        dst = to / name
        i = 1
        while dst.exists():
            dst = to / f"{Path(name).stem} ({i}){Path(name).suffix}"
            i += 1
        tmp = to / f".{dst.name}.part"
        tmp.write_bytes(data)
        tmp.rename(dst)
        return {"ok": True, "path": str(dst), "say": f"{dst.name} is on the laptop."}

    body = h._body()
    if path == "context":
        c = {k: body.get(k) for k in ("app", "title", "url", "text", "idle", "locked", "display")}
        prev, prev_t = st["ctx"], st["ctx_t"]
        if prev and prev.get("app") and not prev.get("locked") and float(prev.get("idle") or 0) < ACTIVE_FOR:
            _act_add(d, prev["app"], min(time.time() - prev_t, 120))
            _to_vault(d)
        if c.get("text") is None and prev and prev.get("app") == c.get("app") and prev.get("title") == c.get("title"):
            c["text"] = prev.get("text")  # (the Mac only sends the text when it changed)
        c["text"] = (c.get("text") or "")[:6000]
        st["ctx"], st["ctx_t"] = c, time.time()
        try:  # what "it" means: the window he's in on the Mac, when he's there
            from batsy import focus

            if d == pick() and hasattr(focus, "note_mac"):
                focus.note_mac(c)
        except Exception:
            pass
        return {"ok": True}
    if path == "ask":
        kind = str(body.get("kind") or "")
        attach = None
        if body.get("image"):
            p = _save_image(str(body["image"]), kind or "photo")
            if p is None:
                return {"ok": False, "say": "That picture didn't come through."}
            attach = (p, KIND_SAYS.get(kind, KIND_SAYS["photo"]).format(nm=st["name"]))
        elif body.get("path"):  # a file uploaded with to=ask a moment ago
            p = Path(str(body["path"])).resolve()
            if ASKED.resolve() not in p.parents or not p.is_file():
                return {"ok": False, "say": "I can't find that file."}
            attach = (p, KIND_SAYS["file"].format(nm=st["name"]) + f" ({p.name})")
        return ask(hub, str(body.get("text") or ""), attach, speak=bool(body.get("speak")), dev=d)
    if path == "answer":
        yes, cid = bool(body.get("yes")), body.get("cid")
        if cid == "app" or cid is None:
            ok = app.answer_pending("yes" if yes else "no")
        else:
            from batsy import web

            ok = web.CONFIRMS.answer(int(cid), yes)
        return {"ok": ok, "say": ("Okay." if yes else "Okay, I won't.") if ok else "That question has gone."}
    if path == "event":
        if body.get("kind") == "watch":
            w = _watches.pop(str(body.get("wid", "")), None)
            label = (w or {}).get("label") or body.get("text") or "what you asked me to watch"
            said = f"On your {st['name']}: {label} {'is gone' if (w or {}).get('gone') else 'just showed up'}."
            notify("Batsy", said, to=d)
            app.announce(said, kind="mac")
            return {"ok": True}
        return {"ok": False, "error": "unknown event"}
    return {"error": "no such thing"}
