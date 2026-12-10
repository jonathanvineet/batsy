"""Global shortcuts and the talk key, from Settings. Uses the `keyboard` package (and `mouse` for the side buttons);
both work in every app without admin rights."""
from __future__ import annotations

import logging
import threading

from batsywin import config

log = logging.getLogger("batsy.keys")

try:
    import keyboard
except Exception as e:  # (not on this OS, or not installed)
    keyboard = None
    log.warning("keyboard: %s", e)
try:
    import mouse
except Exception:
    mouse = None

ACTIONS: dict = {}              # shortcut id -> fn (set by main)
_suspended = [False]
_talk = {"down": None, "up": None, "other": None}   # set by talk.py
MODIFIERS = {"right ctrl", "right alt", "right shift", "alt gr", "left ctrl", "left alt", "left shift", "ctrl", "alt",
             "shift", "left windows", "right windows", "windows"}
SAME = {"right alt": {"right alt", "alt gr"}, "alt gr": {"right alt", "alt gr"}, "menu": {"menu", "apps", "application"}}


def on_talk(down, up, other) -> None:
    _talk.update(down=down, up=up, other=other)


def reload() -> None:
    """(Re)register every shortcut and the talk key."""
    if keyboard is None:
        return
    try:
        keyboard.unhook_all()
    except Exception:
        pass
    if mouse is not None:
        try:
            mouse.unhook_all()
        except Exception:
            pass
    if _suspended[0]:
        return
    for sid, _, _ in config.SHORTCUTS:
        keys = config.shortcut(sid)
        fn = ACTIONS.get(sid)
        if not keys or not fn:
            continue
        try:
            keyboard.add_hotkey(keys, fn, suppress=True, trigger_on_release=False)
        except Exception as e:
            log.warning("shortcut %s (%s): %s", sid, keys, e)
    _install_talk()


def suspend(on: bool) -> None:
    """While Settings records new keys, nothing fires."""
    _suspended[0] = on
    reload()


def _install_talk() -> None:
    key = (config.get("talk_key") or "").strip().lower()
    if not key:
        return
    held = [False]

    if key.startswith("mouse"):
        if mouse is None:
            log.warning("the mouse package isn't installed: no mouse talk button")
            return
        btn = mouse.X2 if key.endswith("x2") else mouse.X

        def mb(e):
            if getattr(e, "button", None) != btn:
                return
            if e.event_type in (mouse.DOWN, mouse.DOUBLE) and not held[0]:
                held[0] = True
                _talk["down"] and _talk["down"]()
            elif e.event_type == mouse.UP and held[0]:
                held[0] = False
                _talk["up"] and _talk["up"]()

        mouse.hook(mb)
        _watch_other_keys(held, None)
        return

    names = SAME.get(key, {key})
    if key not in MODIFIERS:
        # a key of its own (caps lock, F13, pause…): it does nothing else while it's the talk key
        try:
            keyboard.on_press_key(key, lambda e: _down(held), suppress=True)
            keyboard.on_release_key(key, lambda e: _up(held), suppress=True)
        except Exception as e:
            log.warning("talk key %s: %s", key, e)
        _watch_other_keys(held, names)
        return

    def hook(e):  # a modifier (right ctrl…): it still works as itself; alone, it's talk
        name = (e.name or "").lower()
        if name in names:
            if e.event_type == "down":
                _down(held)
            else:
                _up(held)
        elif e.event_type == "down":
            if held[0] or name == "esc":
                _talk["other"] and _talk["other"](name)

    keyboard.hook(hook)


def _down(held):
    if not held[0]:
        held[0] = True
        _talk["down"] and _talk["down"]()


def _up(held):
    if held[0]:
        held[0] = False
        _talk["up"] and _talk["up"]()


def _watch_other_keys(held, names) -> None:
    def hook(e):
        name = (e.name or "").lower()
        if e.event_type == "down" and (names is None or name not in names) and (held[0] or name == "esc"):
            _talk["other"] and _talk["other"](name)

    keyboard.hook(hook)


# --- recording new keys (Settings) -----------------------------------------------------------------------------------
def record_combo(done) -> None:
    """Wait for a key combination (in a thread). done(keys) / done("") for Esc (cancel) / done(None) for ⌫ (off)."""
    if keyboard is None:
        return done("")

    def run():
        suspend(True)
        try:
            keys = keyboard.read_hotkey(suppress=False)
        except Exception:
            keys = ""
        finally:
            suspend(False)
        if keys in ("esc", "escape"):
            done("")
        elif keys in ("backspace", "delete"):
            done(None)
        else:
            done(keys)

    threading.Thread(target=run, daemon=True).start()


def record_key(done) -> None:
    """Wait for one key (the talk key). done(name) / done("") for Esc."""
    if keyboard is None:
        return done("")

    def run():
        suspend(True)
        try:
            while True:
                e = keyboard.read_event(suppress=False)
                if e.event_type == "down":
                    name = (e.name or "").lower()
                    break
        except Exception:
            name = ""
        finally:
            suspend(False)
        done("" if name in ("esc", "escape") else name)

    threading.Thread(target=run, daemon=True).start()


def valid_combo(keys: str) -> bool:
    """A plain letter would fire every time you type it: needs ctrl, alt or windows (F-keys may go alone)."""
    parts = [p.strip() for p in keys.lower().split("+") if p.strip()]
    if not parts:
        return False
    if any(p in ("ctrl", "alt", "windows", "left windows", "right windows", "right ctrl", "right alt", "left ctrl",
                 "left alt", "alt gr") for p in parts[:-1]):
        return True
    return len(parts) == 1 and parts[0].startswith("f") and parts[0][1:].isdigit()


def pretty(keys: str) -> str:
    if not keys:
        return "None"
    return "+".join(p.strip().title().replace("Ctrl", "Ctrl").replace("Windows", "Win") for p in keys.split("+"))
