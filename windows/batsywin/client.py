"""Talks to Batsy's hub on the laptop (batsy/macapi.py and the phone API) over Tailscale. No token: the hub knows who
this PC is by its Tailscale login.

Two modes, decided by that login (who(), from /api/web/me):
- you (the laptop's own login): the Mac API: Batsy sees, hears and acts on this PC, with all of Batsy behind it.
- a friend (a login in the laptop's [files] senders): friend mode, on the website's routes (batsy/web.py): their own
  chat, with web search and the pictures they attach, and their own brain. Nothing of yours, and Batsy can't act
  on their PC."""
from __future__ import annotations

import base64
import json
import threading
import socket
import urllib.error
import urllib.parse
import urllib.request

from batsywin import VERSION, config


class BatsyError(Exception):
    pass


WHO: dict = {}  # {owner: bool, name: str} once known (who())


def who(fresh: bool = False) -> dict:
    """Who the laptop says this PC is: {owner, name}. Raises BatsyError if it doesn't know this login."""
    if WHO and not fresh:
        return WHO
    try:
        r = call("/api/web/me", timeout=15, quiet403=True)
    except BatsyError:
        WHO.clear()
        raise
    WHO.clear()
    WHO.update(owner=bool(r.get("owner")), name=str(r.get("name") or ""), login=str(r.get("login") or ""))
    return WHO


def friend() -> bool:
    """True on a friend's PC (known: who() has answered and it isn't you)."""
    return bool(WHO) and not WHO.get("owner")


def url(path: str) -> str:
    base = (config.get("host") or "").strip().rstrip("/")
    if "://" not in base:
        base = "http://" + base
    return base + path


def call(path: str, method: str = "GET", body: dict | None = None, raw: bytes | None = None,
         timeout: float = 300, quiet403: bool = False) -> dict:
    headers = {"User-Agent": f"BatsyWindows/{VERSION}", "X-Batsy-Device": "windows",
               "X-Batsy-Name": config.get("device_name") or "Windows PC", "X-Batsy-Version": VERSION}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        data = raw
        headers["Content-Type"] = "application/octet-stream"
    req = urllib.request.Request(url(path), data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return _json(r.read())
    except urllib.error.HTTPError as e:
        obj = _json(e.read())
        if e.code == 403 and (quiet403 or not obj.get("say")):
            if obj.get("login"):  # a login the laptop doesn't know
                raise BatsyError(f"Batsy doesn't know this PC's Tailscale login ({obj['login']}). Ask the laptop's "
                                 "owner to add it to Batsy's friends ([files] senders).") from None
            raise BatsyError("Batsy refused this: it's only for the laptop's owner." if friend()
                             else "Batsy refused this PC. Is it signed in to Tailscale?") from None
        if obj.get("say"):
            return obj
        if e.code == 404:
            raise BatsyError("The laptop is running older Batsy code (no PC support yet). Update Batsy there.") from None
        raise BatsyError(f"Batsy said {e.code}{': ' + obj['error'] if obj.get('error') else ''}") from None
    except (urllib.error.URLError, socket.timeout, ConnectionError, TimeoutError) as e:
        reason = getattr(e, "reason", e)
        raise BatsyError(f"Can't reach the laptop at {config.get('host')} ({reason}). Is Tailscale on?") from None


def _json(b: bytes) -> dict:
    try:
        o = json.loads(b or b"{}")
        return o if isinstance(o, dict) else {}
    except ValueError:
        return {}


# --- asking ----------------------------------------------------------------------------------------------------------
def ask(text: str, image: bytes | None = None, kind: str | None = None, path: str | None = None) -> str:
    if friend():  # their own chat: web search, the picture, their brain
        body = {"text": text, "kind": kind or ""}
        if image:
            body["image"] = base64.b64encode(image).decode()
        if path:
            return "In friend mode Batsy can't read files. Paste the text instead."
        return call("/api/web/ask", "POST", body, timeout=300).get("say") or "Done."
    body = {"text": text, "speak": bool(config.get("speak_laptop"))}
    if image:
        body["image"] = base64.b64encode(image).decode()
    if kind:
        body["kind"] = kind
    if path:
        body["path"] = path
    return call("/api/mac/ask", "POST", body).get("say") or "Done."


def voice(audio: bytes) -> tuple[str, str]:
    if friend():
        r = call("/api/web/voice", "POST", raw=audio)
        return r.get("heard") or "", r.get("say") or ""
    r = call(f"/api/mac/voice?speak={1 if config.get('speak_laptop') else 0}", "POST", raw=audio)
    return r.get("heard") or "", r.get("say") or ""


def upload(path: str, to: str) -> dict:
    """to: "inbox" (arrives like a Taildrop file: filed under you and announced) or "ask" (kept for a question)."""
    if friend():
        return {"say": "To send a file to the laptop, use Taildrop (right-click it → Send with Tailscale)."}
    import os

    with open(path, "rb") as f:
        data = f.read()
    name = urllib.parse.quote(os.path.basename(path))
    return call(f"/api/mac/upload?name={name}&to={to}", "POST", raw=data, timeout=900)


def note(text: str) -> str:
    if friend():  # into their own brain
        return call("/api/web/brain/add", "POST", {"text": text}).get("say") or "Remembered."
    return call("/api/brain", "POST", {"text": text}).get("say") or "Noted."


def listening(body: dict) -> None:
    """The talk key, mirrored on the laptop's overlay (fire and forget: never holds up talking). Not for friends."""
    if friend():
        return

    def go():
        try:
            call("/api/mac/listening", "POST", body, timeout=3, quiet403=True)
        except Exception:
            pass

    threading.Thread(target=go, daemon=True).start()


def stop() -> None:
    if friend():
        return
    try:
        call("/api/batsy", "POST", {"action": "stop"}, timeout=10)
    except BatsyError:
        pass


def spotify(action: str) -> str:
    if friend():
        return ""
    try:
        return call("/api/spotify", "POST", {"action": action}, timeout=15).get("say") or ""
    except BatsyError:
        return ""


def answer(cid, yes: bool) -> str:
    try:
        return call("/api/mac/answer", "POST", {"cid": cid, "yes": yes}, timeout=15).get("say") or ""
    except BatsyError as e:
        return str(e)


def brain() -> dict:
    """A friend's own brain: {instructions, memories: [str]}."""
    return call("/api/web/brain", timeout=20)


def save_brain(instructions: str, memories: str) -> dict:
    return call("/api/web/brain", "POST", {"instructions": instructions, "memories": memories}, timeout=20)
