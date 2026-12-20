"""Reading pictures sent to the company group (slicer screenshots, photos of parts, a customer's drawing).

Two readers, in this order:
  1. tesseract on this machine: free, private, enough for plain text. Always runs first.
  2. Gemini (GEMINI_API_KEY in ~/.config/batsy/env) for the pictures that need real understanding or exact numbers.
A picture whose text looks like money or ID papers (UPI / bank / transaction / Aadhaar / PAN ...) NEVER leaves this
machine: only the local OCR is used for it, and the reply says so.
"""
import base64
import json
import logging
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.shop.vision")
DIR = DATA_DIR / "shop" / "wa_images"
MODELS = ("gemini-3.5-flash-lite", "gemini-3.5-flash")  # the first that answers (flash-latest thinks too long: timed out)
PRIVATE = re.compile(r"\b(upi|utr|vpa|ifsc|a/?c\s*(?:no|number)|account\s*(?:no|number)|transaction\s*(?:id|ref)|"
                     r"txn|paid to|payment (?:successful|received|id)|debited|credited|aadhaa?r|\bpan\b|passport|"
                     r"driving licen[cs]e|date of birth|\bdob\b|\bcvv\b|\botp\b|password)\b", re.I)
PROMPT = ("This picture was sent in a 3D-printing company's group chat. Read it exactly: every visible word and number, "
          "unit and name. If it is a slicer screenshot (Bambu Studio, OrcaSlicer, Cura), list the part/file name, the "
          "printer, material, layer height, filament used in grams (total), model print time and total time. If it is "
          "a photo of a print or a part, say what it is and any defect you can see. If it is a drawing or a model, give "
          "its dimensions if shown. Reply in plain text, under 120 words. Never guess a number you cannot read: write "
          "'unclear' instead.")
_down_until = 0.0


def save(data: bytes, sender: str, ext: str = "jpg") -> Path:
    DIR.mkdir(parents=True, exist_ok=True)
    f = DIR / f"{int(time.time())}-{re.sub(r'\D', '', sender)[-10:] or 'x'}.{ext}"
    f.write_bytes(data)
    f.chmod(0o600)
    for old in sorted(DIR.glob("*"))[:-60]:  # a few weeks of pictures at most
        old.unlink(missing_ok=True)
    return f


def recent(minutes: int = 25, n: int = 3) -> list[Path]:
    """The latest pictures the group sent (a photo comes first, the question after it)."""
    if not DIR.exists():
        return []
    cut = time.time() - minutes * 60
    return [p for p in sorted(DIR.glob("*"), key=lambda p: p.stat().st_mtime)[-n:] if p.stat().st_mtime >= cut and p.suffix != ".webp"]  # (stickers are webp)


def ocr(path: Path) -> str:
    try:
        r = subprocess.run(["tesseract", str(path), "-", "--psm", "11"], capture_output=True, text=True, timeout=60)
        return re.sub(r"\n{2,}", "\n", r.stdout or "").strip()
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("vision: tesseract: %s", e)
        return ""


def _key() -> str:
    k = os.environ.get("GEMINI_API_KEY", "")
    if k:
        return k
    try:
        for line in (Path.home() / ".config/batsy/env").read_text().splitlines():
            if line.startswith("GEMINI_API_KEY="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def gemini(path: Path, question: str = "") -> str:
    global _down_until
    key = _key()
    if not key or time.time() < _down_until:
        return ""
    mime = {"png": "image/png", "webp": "image/webp"}.get(path.suffix.lstrip(".").lower(), "image/jpeg")
    body = json.dumps({"contents": [{"parts": [
        {"text": PROMPT + (f"\nThey asked: {question[:300]}" if question else "")},
        {"inline_data": {"mime_type": mime, "data": base64.b64encode(path.read_bytes()).decode()}}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 700}}).encode()
    for model in MODELS:
        req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                     body, {"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            j = json.loads(urllib.request.urlopen(req, timeout=60).read())
            parts = ((j.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            text = " ".join(p.get("text", "") for p in parts if p.get("text")).strip()
            if text:
                return text
        except urllib.error.HTTPError as e:
            if e.code == 429:
                _down_until = time.time() + 300
                log.warning("vision: gemini rate limited, using OCR for 5 min")
                return ""
            log.info("vision: gemini %s: HTTP %s", model, e.code)  # 404: that name is gone, try the next
        except Exception as e:
            log.warning("vision: gemini %s: %s", model, e)
            return ""
    return ""


def read(path: Path, question: str = "") -> dict:
    """{'text': what the picture says, 'how': 'gemini'|'ocr'|'ocr (private)', 'private': bool}"""
    if path in _done:  # each picture is read once (and sent to Gemini at most once)
        return _done[path]
    r = _read(path, question)
    _done[path] = r
    return r


_done: dict = {}


def _read(path: Path, question: str) -> dict:
    text = ocr(path)
    if PRIVATE.search(text):
        return {"text": text[:1500], "how": "ocr (private)", "private": True}
    g = gemini(path, question)
    if g:
        return {"text": g, "how": "gemini", "private": False}
    return {"text": text[:1500], "how": "ocr", "private": False}
