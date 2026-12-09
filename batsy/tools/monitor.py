"""Watchers that run in the background and speak up: timers, custom monitors, and a health check."""
import json
import subprocess
import threading
import time
import uuid

import psutil

from batsy.config import DATA_DIR

STATE_FILE = DATA_DIR / "monitors.json"
_lock = threading.RLock()
_items: dict[str, dict] = {}
last_fired: dict | None = None  # the reminder that just went off, for "snooze" / "remind me again in 10 minutes"


def _save() -> None:
    with _lock:
        data = json.dumps(_items, indent=1)
    STATE_FILE.write_text(data)


def _load() -> None:
    if STATE_FILE.exists():
        try:
            _items.update(json.loads(STATE_FILE.read_text()))
        except ValueError:
            pass


def _check(item: dict) -> tuple[bool, str]:
    p = subprocess.run(["bash", "-lc", item["command"]], capture_output=True, text=True,
                       timeout=max(10, item["interval"]), errors="replace")
    out = p.stdout.strip()
    mode = item["mode"]
    if mode == "until_success":
        return p.returncode == 0, out
    if mode == "until_failure":
        return p.returncode != 0, out
    # on_change: fire whenever output differs from the last run
    changed = item.get("last_output") is not None and out != item["last_output"]
    item["last_output"] = out
    return changed, out


def _loop(ctx) -> None:
    global last_fired
    while True:
        now = time.time()
        for mid, item in list(_items.items()):
            if now < item["next_run"]:
                continue
            if item["kind"] == "timer":
                late = now - item["next_run"]
                message = item["message"]
                if late > 300 and item.get("what"):  # the laptop was asleep or off when it was due
                    message += time.strftime(" It was due at %-I:%M %p.", time.localtime(item["next_run"]))
                ctx.announce(message, kind="reminder", force=True)  # (he asked for it: it rings even if he's out of the camera's view)
                try:
                    from batsy import vault_capture

                    vault_capture.reminder_fired(message)
                except Exception:
                    pass
                try:  # on your phone too
                    from batsy import push

                    push.notify("Reminder", message, tag=f"reminder-{mid}")
                except Exception:
                    pass
                last_fired = {**item, "fired": now}
                with _lock:
                    _items.pop(mid, None)
                _save()
                continue
            item["next_run"] = now + item["interval"]
            try:
                fired, out = _check(item)
            except subprocess.TimeoutExpired:
                continue
            if fired:
                ctx.announce(f"{item['message']} {out[:200]}".strip() if item.get("speak_output") else item["message"],
                             kind="reminder", force=True)
                if not item.get("repeat"):
                    with _lock:
                        _items.pop(mid, None)
            _save()
        time.sleep(1)


class _Health:
    """Built-in alerts: low battery, overheating, disk filling up. Each alert fires once until it clears."""

    REPEAT_S = 1800  # the same alert at most every 30 minutes, however often it flickers on and off

    def __init__(self, ctx):
        self.ctx, self.active, self.said_at = ctx, set(), {}

    def _flag(self, key: str, condition: bool, message: str, cleared: bool | None = None) -> None:
        """Say it when it starts; re-arm only when `cleared` (default: not condition), and not within 30 min."""
        if condition and key not in self.active:
            self.active.add(key)
            if time.time() - self.said_at.get(key, 0) > self.REPEAT_S:
                self.said_at[key] = time.time()
                self.ctx.announce(message, kind="alert")
        elif (not condition) if cleared is None else cleared:
            self.active.discard(key)

    def run(self) -> None:
        cfg = self.ctx.cfg
        while True:
            try:
                b = psutil.sensors_battery()
                if b:
                    low = cfg.get("monitor.battery_low_percent")
                    self._flag("battery", not b.power_plugged and b.percent <= low,
                               f"Heads up, battery is at {b.percent:.0f} percent. Plug in soon.")
                temps = psutil.sensors_temperatures() if hasattr(psutil, "sensors_temperatures") else {}
                hottest = max((e.current for es in (temps or {}).values() for e in es), default=0)
                limit = cfg.get("monitor.cpu_temp_high_c")
                self._flag("temp", hottest >= limit, f"Warning, the laptop is running hot at {hottest:.0f} degrees.",
                           cleared=hottest < limit - 8)  # hovering around the limit isn't a new warning each time
                pc = getattr(getattr(self.ctx, "hub", None), "pc_stats", None) or {}  # fresh while the phone watches
                if pc.get("online") and pc.get("temp") is not None:
                    self._flag("pc-temp", pc["temp"] >= limit, f"Warning, the PC is running hot at {pc['temp']:.0f} degrees.",
                               cleared=pc["temp"] < limit - 8)
                free_gb = psutil.disk_usage("/").free / 1e9
                self._flag("disk", free_gb < cfg.get("monitor.disk_free_low_gb"),
                           f"Disk space is low, only {free_gb:.1f} gigabytes free.")
            except Exception:
                pass
            time.sleep(cfg.get("monitor.health_interval"))


def add_reminder(due: float, what: str | None, message: str | None = None) -> str:
    """A one-off reminder (or timer when `what` is None) at an absolute time. Returns its id."""
    mid = uuid.uuid4().hex[:6]
    with _lock:
        _items[mid] = {"kind": "timer", "message": message or (f"Reminder: {what}." if what else "Your timer is done."),
                       "what": what or "", "next_run": due, "created": time.time()}
    _save()
    if what:
        try:
            from batsy import vault_capture

            vault_capture.reminder_set(what, due)
        except Exception:
            pass
    return mid


def reminders() -> list[tuple[str, dict]]:
    """Pending timers and reminders, soonest first."""
    with _lock:
        items = [(mid, dict(it)) for mid, it in _items.items() if it["kind"] == "timer"]
    return sorted(items, key=lambda x: x[1]["next_run"])


def cancel(mid: str) -> bool:
    with _lock:
        gone = _items.pop(mid, None) is not None
    if gone:
        _save()
    return gone


def start_background(ctx) -> None:
    _load()
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="monitors").start()
    threading.Thread(target=_Health(ctx).run, daemon=True, name="health").start()


def register(reg):
    @reg.tool(
        "set_timer",
        "Set a timer or reminder. Batsy speaks `message` when it fires. Survives restarts.",
        {
            "seconds": {"type": "number", "description": "delay from now"},
            "message": {"type": "string", "description": "what to say when it fires, e.g. 'Time to take the pizza out.'"},
        },
        ["seconds", "message"],
    )
    def set_timer(ctx, seconds, message):
        mid = uuid.uuid4().hex[:6]
        with _lock:
            _items[mid] = {"kind": "timer", "message": message, "next_run": time.time() + seconds,
                           "created": time.time()}
        _save()
        return f"Timer {mid} set for {seconds:.0f}s from now."

    @reg.tool(
        "add_monitor",
        "Watch something in the background by running a bash check every `interval` seconds, and speak "
        "`message` when it triggers. Modes: until_success (exit 0 = trigger, e.g. 'ping -c1 -W1 host'), "
        "until_failure (non-zero = trigger, e.g. 'pgrep -x firefox'), on_change (stdout changed, e.g. "
        "'ls ~/Downloads'). Monitors persist across restarts.",
        {
            "name": {"type": "string"},
            "command": {"type": "string"},
            "interval": {"type": "integer", "description": "seconds between checks (default 30)"},
            "mode": {"type": "string", "enum": ["until_success", "until_failure", "on_change"]},
            "message": {"type": "string"},
            "repeat": {"type": "boolean", "description": "keep watching after it fires (default false)"},
            "speak_output": {"type": "boolean", "description": "read the command's output after the message"},
        },
        ["name", "command", "mode", "message"],
    )
    def add_monitor(ctx, name, command, mode, message, interval=30, repeat=False, speak_output=False):
        mid = uuid.uuid4().hex[:6]
        with _lock:
            _items[mid] = {"kind": "monitor", "name": name, "command": command, "mode": mode, "message": message,
                           "interval": max(2, interval), "repeat": repeat, "speak_output": speak_output,
                           "next_run": time.time(), "created": time.time()}
        _save()
        return f"Monitor {mid} '{name}' is running every {interval}s."

    @reg.tool(
        "monitors",
        "List or remove timers and monitors.",
        {"action": {"type": "string", "enum": ["list", "remove"]}, "id": {"type": "string"}},
        ["action"],
    )
    def monitors(ctx, action, id=None):
        if action == "remove":
            with _lock:
                removed = _items.pop(id or "", None)
            _save()
            return f"Removed {id}." if removed else f"No monitor {id}."
        if not _items:
            return "No timers or monitors."
        rows = []
        with _lock:
            snapshot = list(_items.items())
        for mid, it in snapshot:
            if it["kind"] == "timer":
                rows.append(f"[{mid}] timer in {max(0, it['next_run'] - time.time()):.0f}s: {it['message']}")
            else:
                rows.append(f"[{mid}] {it['name']} ({it['mode']}, every {it['interval']}s): {it['command']}")
        return "\n".join(rows)
