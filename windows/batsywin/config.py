"""Settings, in %APPDATA%\\Batsy\\settings.json. Everything here is changeable in Settings (the tray icon)."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

DIR = Path(os.environ.get("APPDATA") or Path.home()) / "Batsy"
FILE = DIR / "settings.json"

# (id, what it does, default keys). Keys are written the `keyboard` package's way: "ctrl+alt+space", "f9".
SHORTCUTS = [
    ("bar", "Ask Batsy (the command bar)", "ctrl+alt+space"),
    ("space", "Batsy Space", "ctrl+alt+b"),
    ("screen", "Ask about my screen", "ctrl+alt+s"),
    ("window", "Ask about this window", "ctrl+alt+w"),
    ("area", "Ask about an area", "ctrl+alt+a"),
    ("clipboard", "Send the clipboard", "ctrl+alt+v"),
    ("text", "Copy text from an area", "ctrl+alt+t"),
    ("stop", "Stop Batsy talking", "ctrl+alt+q"),
]

# keys that make good talk keys (or record any other in Settings)
TALK_KEYS = ["right ctrl", "right alt", "right shift", "caps lock", "scroll lock", "pause", "insert", "menu",
             "f13", "f14", "f15", "f16", "f17", "f18", "f19", "f20", "mouse x", "mouse x2", ""]

DEFAULTS = {
    "host": "http://workstation:8765",
    "device_name": "Windows PC",            # what Batsy calls this computer
    "ambient": True,                       # tell Batsy what's on the screen (text read here; never a picture)
    "paused_until": 0.0,
    "talk_key": "right ctrl",              # hold it and talk ("" = off)
    "talk_toggle": False,                  # press to start, press again to send (instead of holding)
    "min_hold": 0.15,                      # shorter = a tap, not talking
    "speak_here": False,                   # read answers aloud on this PC
    "speak_laptop": False,                 # and on the laptop
    "speech_rate": 1,                      # -10 (slow) … 10 (fast)
    "hud_place": "top",                    # top | topRight | bottom | bottomRight
    "hud_seconds": 30,                     # the longest an answer stays up
    "space_corner": True,                  # resting the mouse in the top-right corner opens Batsy Space
    "smart_clipboard": True,               # copy an error: Batsy offers to explain it
    "start_at_login": True,
    "excluded": ["1password.exe", "keepass.exe", "keepassxc.exe", "bitwarden.exe", "lastpass.exe", "dashlane.exe",
                 "enpass.exe", "keeper.exe", "credentialuibroker.exe"],
    "shortcuts": {k: v for k, _, v in SHORTCUTS},
}

_lock = threading.Lock()
_data: dict = {}


def load() -> None:
    global _data
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    merged = {**DEFAULTS, **d}
    merged["shortcuts"] = {**DEFAULTS["shortcuts"], **(d.get("shortcuts") or {})}
    _data = merged


def get(key: str):
    if not _data:
        load()
    return _data.get(key, DEFAULTS.get(key))


def set(key: str, value) -> None:  # noqa: A001 (it's config.set)
    with _lock:
        if not _data:
            load()
        _data[key] = value
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_data, indent=2), encoding="utf-8")
        os.replace(tmp, FILE)


def shortcut(sid: str) -> str:
    return (get("shortcuts") or {}).get(sid, "")


def set_shortcut(sid: str, keys: str) -> None:
    """Set one, taking the same keys off any other action."""
    s = dict(get("shortcuts") or {})
    keys = keys.strip().lower()
    if keys:
        for k, v in list(s.items()):
            if k != sid and v == keys:
                s[k] = ""
    s[sid] = keys
    set("shortcuts", s)


def ambient_paused() -> bool:
    import time

    return not get("ambient") or time.time() < float(get("paused_until") or 0)
