"""Talks to Batsy's hub on the laptop (batsy/macapi.py and the phone API) over Tailscale. No token: the hub knows this
PC is you by its Tailscale login."""
from __future__ import annotations

import base64
import json
import socket
import urllib.error
import urllib.parse
import urllib.request

from batsywin import VERSION, config


class BatsyError(Exception):
    pass


def url(path: str) -> str:
    base = (config.get("host") or "").strip().rstrip("/")
    if "://" not in base:
        base = "http://" + base
    return base + path


def call(path: str, method: str = "GET", body: dict | None = None, raw: bytes | None = None,
         timeout: float = 300) -> dict:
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
        if obj.get("say"):
            return obj
        if e.code == 403:
            raise BatsyError("Batsy refused this PC. It only answers your own Tailscale login.") from None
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
    body = {"text": text, "speak": bool(config.get("speak_laptop"))}
    if image:
        body["image"] = base64.b64encode(image).decode()
    if kind:
        body["kind"] = kind
    if path:
        body["path"] = path
    return call("/api/mac/ask", "POST", body).get("say") or "Done."


def voice(audio: bytes) -> tuple[str, str]:
    r = call(f"/api/mac/voice?speak={1 if config.get('speak_laptop') else 0}", "POST", raw=audio)
    return r.get("heard") or "", r.get("say") or ""


def upload(path: str, to: str) -> dict:
    """to: "inbox" (arrives like a Taildrop file: filed under you and announced) or "ask" (kept for a question)."""
    import os

    with open(path, "rb") as f:
        data = f.read()
    name = urllib.parse.quote(os.path.basename(path))
    return call(f"/api/mac/upload?name={name}&to={to}", "POST", raw=data, timeout=900)


def note(text: str) -> str:
    return call("/api/brain", "POST", {"text": text}).get("say") or "Noted."


def stop() -> None:
    try:
        call("/api/batsy", "POST", {"action": "stop"}, timeout=10)
    except BatsyError:
        pass


def spotify(action: str) -> str:
    try:
        return call("/api/spotify", "POST", {"action": action}, timeout=15).get("say") or ""
    except BatsyError:
        return ""


def answer(cid, yes: bool) -> str:
    try:
        return call("/api/mac/answer", "POST", {"cid": cid, "yes": yes}, timeout=15).get("say") or ""
    except BatsyError as e:
        return str(e)
