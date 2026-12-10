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
  POST /api/mac/upload?name=&to=  raw file body. to=inbox: arrives like a Taildrop file. to=ask: kept for a question
  POST /api/mac/shot?id=          raw JPEG: the answer to a "shot" command
  POST /api/mac/answer            {cid: int | "app", yes: bool}: Yes / No on a notification
  POST /api/mac/event             {kind: "watch", id, label, text}: something the Mac was watching for happened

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

STATE: dict = {"seen": 0.0, "ctx": None, "ctx_t": 0.0, "version": "", "name": "Mac"}
_cmds: list[dict] = []
_cond = threading.Condition()
_shots: dict[str, dict] = {}
_watches: dict[str, dict] = {}
_n = [0]
_act_lock = threading.Lock()


# --- what Batsy knows about the Mac -------------------------------------------------------------------------------------
def online() -> bool:
    return time.time() - STATE["seen"] < ONLINE_FOR


def idle_s() -> float | None:
    c = STATE["ctx"]
    if not c or not online():
        return None
    return float(c.get("idle") or 0) + (time.time() - STATE["ctx_t"])


def active(within: float = ACTIVE_FOR) -> bool:
    """He's using the Mac right now (a key or the mouse in the last couple of minutes)."""
    i = idle_s()
    return i is not None and i < within


def lines(full: bool = False) -> list[str]:
    """For world.block (short) and context.full (full): what's on the Mac, so "this error" means something."""
    c = STATE["ctx"]
    if not c or not online():
        return []
    age = time.time() - STATE["ctx_t"]
    if age > 600:
        return []
    i = idle_s() or 0
    where = c.get("app") or "?"
    if c.get("title"):
        where += f" — {c['title'][:120]}"
    if c.get("url"):
        where += f" ({c['url'][:160]})"
    who = "Jonathan is at his Mac" if i < ACTIVE_FOR else f"His Mac is idle ({round(i / 60)} min)"
    out = [f"{who}. On its screen ({_ago(age)}): {where}."]
    text = " ".join((c.get("text") or "").split())
    if text:
        n = 2500 if full else 700
        out.append(f"Text on the Mac's screen (read on the Mac; \"this\"/\"the error\" probably means this): "
                   f"{text[:n]}{'…' if len(text) > n else ''}")
    if full:
        today = activity_today()
        if today:
            out.append("Mac today: " + ", ".join(f"{a} {_dur(s)}" for a, s in today[:6]) + ".")
    return out


def _ago(s: float) -> str:
    return "just now" if s < 20 else f"{round(s)} s ago" if s < 90 else f"{round(s / 60)} min ago"


def _dur(s: float) -> str:
    m = round(s / 60)
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"


# --- time on the Mac, per app (today) -------------------------------------------------------------------------------------
def _act_load() -> dict:
    try:
        d = json.loads(ACTIVITY.read_text())
        return d if d.get("day") == dt.date.today().isoformat() else {"day": dt.date.today().isoformat(), "apps": {}}
    except (OSError, ValueError):
        return {"day": dt.date.today().isoformat(), "apps": {}}


def _act_add(app_name: str, secs: float) -> None:
    if not app_name or secs <= 0:
        return
    with _act_lock:
        d = _act_load()
        d["apps"][app_name] = d["apps"].get(app_name, 0) + secs
        try:
            ACTIVITY.write_text(json.dumps(d))
        except OSError:
            pass


def activity_today() -> list[tuple[str, float]]:
    return sorted(_act_load()["apps"].items(), key=lambda kv: -kv[1])


_vault_t = [0.0]


def _to_vault() -> None:
    """Today's time on the Mac, in today's daily note (a block of its own, rewritten every 15 minutes)."""
    if time.time() - _vault_t[0] < 900:
        return
    _vault_t[0] = time.time()
    today = [(a, s) for a, s in activity_today() if s >= 120]
    if not today:
        return

    def write():
        try:
            from batsy import vault

            p = vault.daily(vault.today())
            vault.set_block(p, "mac", "\n".join(f"- {a}: {_dur(s)}" for a, s in today[:10]), "On the Mac")
        except Exception as e:
            log.debug("mac vault: %s", e)

    threading.Thread(target=write, daemon=True, name="mac-vault").start()


# --- telling the Mac to do things -----------------------------------------------------------------------------------------
def send(kind: str, **data) -> bool:
    """Queue a command for the Mac. False when the app isn't running (nothing is queued then)."""
    if not online():
        return False
    with _cond:
        _n[0] += 1
        _cmds.append({"id": str(_n[0]), "kind": kind, "t": time.time(), **data})
        del _cmds[:-30]
        _cond.notify_all()
    return True


def notify(title: str, body: str, url: str = "") -> bool:
    return send("notify", title=title, body=body, url=url)


def confirm(cid, question: str) -> bool:
    return send("confirm", cid=cid, question=question)


def grab(out: Path, timeout: float = 10) -> str | None:
    """A screenshot of the Mac, saved to `out` (JPEG). Returns an error string or None."""
    if not online():
        return "the Mac app isn't running (open Batsy on the Mac)"
    with _cond:
        _n[0] += 1
        sid = f"s{_n[0]}"
    box = {"done": threading.Event(), "data": None}
    _shots[sid] = box
    send("shot", sid=sid)
    ok = box["done"].wait(timeout)
    _shots.pop(sid, None)
    if not ok or not box["data"]:
        return "the Mac didn't send its screen (is Screen Recording allowed for Batsy in System Settings?)"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(box["data"])
    return None


def watch(text: str, label: str = "", gone: bool = False) -> str:
    """Watch the Mac's screen (on the Mac, by its own OCR, every few seconds) until `text` shows up (or goes away)."""
    wid = f"w{int(time.time())}"
    _watches[wid] = {"text": text, "label": label or text, "gone": gone, "t": time.time()}
    if not send("watch", wid=wid, text=text, gone=gone):
        _watches.pop(wid, None)
        return "The Mac app isn't running, so I can't watch its screen."
    return f"Watching your Mac's screen. I'll tell you when {'“' + text + '” goes away' if gone else '“' + text + '” shows up'}."


# --- asking from the Mac --------------------------------------------------------------------------------------------------
KIND_SAYS = {"screen": "a screenshot of the user's Mac screen right now",
             "window": "a screenshot of the window the user is working in on their Mac",
             "region": "the part of their Mac screen the user just selected",
             "clipboard": "an image the user copied on their Mac",
             "photo": "a picture the user sent from their Mac",
             "file": "a file the user sent from their Mac"}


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


def ask(hub, text: str, attach: tuple[Path, str] | None = None, speak: bool = False) -> dict:
    """A request typed (or spoken, or attached) on the Mac: handled like any other, answered as text on the Mac."""
    app = hub.app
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
    return {"ok": True, "say": " ".join(dict.fromkeys(said)) or "Done."}


def _transcribe(app, raw: bytes) -> str:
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

    with activity.work("Your Mac's mic", "voice", "Transcribing what you said on the Mac"):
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
    STATE["seen"] = time.time()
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
        STATE["version"] = h.headers.get("X-Batsy-Mac", STATE["version"])
        end = time.time() + timeout
        with _cond:
            while True:
                fresh = [c for c in _cmds if not after or _num(c["id"]) > _num(after)]
                fresh = [c for c in fresh if time.time() - c["t"] < 120]  # (a screenshot asked 5 min ago is stale)
                if fresh or time.time() >= end:
                    break
                _cond.wait(min(5, end - time.time()))
                STATE["seen"] = time.time()
        return {"cmds": fresh, "last": _cmds[-1]["id"] if _cmds else after}
    if path == "state":
        return {"online": True, "watching": list(_watches.values()), "activity": activity_today()[:8]}
    return {"error": "no such thing"}


def _num(s: str) -> int:
    try:
        return int(s)
    except ValueError:
        return 0


def _post(hub, path: str, q: dict, h) -> dict | None:
    app = hub.app
    if path == "shot":
        data = _raw(h, 25_000_000)
        box = _shots.get(q.get("id", ""))
        if box:
            box["data"] = data
            box["done"].set()
        return {"ok": bool(box)}
    if path == "voice":
        raw = _raw(h, 20_000_000)
        text = _transcribe(app, raw)
        log.info("mac mic: %r", text)
        if not text:
            return {"ok": True, "heard": "", "say": "I didn't catch that."}
        app.speaker.unhush()
        r = ask(hub, text, speak=q.get("speak") == "1")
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
        prev, prev_t = STATE["ctx"], STATE["ctx_t"]
        if prev and prev.get("app") and not prev.get("locked") and float(prev.get("idle") or 0) < ACTIVE_FOR:
            _act_add(prev["app"], min(time.time() - prev_t, 120))
            _to_vault()
        if c.get("text") is None and prev and prev.get("app") == c.get("app") and prev.get("title") == c.get("title"):
            c["text"] = prev.get("text")  # (the Mac only sends the text when it changed)
        c["text"] = (c.get("text") or "")[:6000]
        STATE["ctx"], STATE["ctx_t"] = c, time.time()
        try:  # what "it" means: the window he's in on the Mac, when he's there
            from batsy import focus

            if hasattr(focus, "note_mac"):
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
            attach = (p, KIND_SAYS.get(kind, KIND_SAYS["photo"]))
        elif body.get("path"):  # a file uploaded with to=ask a moment ago
            p = Path(str(body["path"])).resolve()
            if ASKED.resolve() not in p.parents or not p.is_file():
                return {"ok": False, "say": "I can't find that file."}
            attach = (p, KIND_SAYS["file"] + f" ({p.name})")
        return ask(hub, str(body.get("text") or ""), attach, speak=bool(body.get("speak")))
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
            said = f"On your Mac: {label} {'is gone' if (w or {}).get('gone') else 'just showed up'}."
            notify("Batsy", said)
            app.announce(said, kind="mac")
            return {"ok": True}
        return {"ok": False, "error": "unknown event"}
    return {"error": "no such thing"}
