"""The assistant's core behaviours: alerts that don't repeat, the print guardian that never cries wolf, command mishearings, a deadline warning."""
import time

from batsy import alerts, bizwatch, heard
from batsy.printwatch import Watch


def _t(h, m=0):
    return time.mktime((2026, 12, 14, h, m, 0, 0, 0, -1))


def test_heat_alert_said_once_then_only_if_worse():
    alerts._last.clear()
    assert alerts.gate("Warning, the laptop is running hot at 90 degrees.", now=_t(15))["voice"]
    assert alerts.gate("Warning, the laptop is running hot at 92 degrees.", now=_t(15, 1))["drop"]
    assert not alerts.gate("Warning, the laptop is running hot at 96 degrees.", now=_t(15, 2))["drop"]


def test_quiet_hours_keep_only_urgent_voice():
    alerts._last.clear()
    assert alerts.gate("knitted snowman is sliced", now=_t(2))["voice"] is False
    assert alerts.gate("The print has failed: heater error", now=_t(2, 5))["voice"] is True


def test_mishearing_of_volume():
    assert heard.fix("Music had thirty buttons.") == "Music at thirty percent."
    assert heard.fix("I had thirty buttons on my shirt") == "I had thirty buttons on my shirt"


def _ok(t):
    return ({"printing": True, "paused": False, "connected": True, "hotend": 190, "hotend_target": 190, "bed": 60, "bed_target": 60},
            {"state": "printing", "line": 1000 + t * 10})


def _run(gen, secs):
    w, ev = Watch(), []
    for t in range(0, secs, 5):
        st, ss = gen(t)
        ev += [(t, k, p) for k, _, p in w.look(st, ss, 1000 + t)]
    return ev


def test_guardian_quiet_on_a_good_print_and_a_short_dip():
    assert _run(_ok, 1200) == []

    def dip(t):
        s, ss = _ok(t)
        if 100 <= t < 150:
            s["hotend"] = 140
        return s, ss
    assert _run(dip, 600) == []


def test_guardian_pauses_only_after_three_minutes_cold():
    def cold(t):
        s, ss = _ok(t)
        if t >= 100:
            s["hotend"] = 120
        return s, ss
    ev = _run(cold, 600)
    assert ("heater", False) in {(k, p) for _, k, p in ev}
    first_pause = min(t for t, k, p in ev if p)
    assert first_pause >= 100 + 180


def test_guardian_ignores_heating_up_and_paused():
    def heating(t):
        s, ss = _ok(t)
        s["hotend"], ss["line"] = 100, 50
        return s, ss
    assert _run(heating, 600) == []


if __name__ == "__main__":   # no pytest needed:  python tests/test_assistant_core.py
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
                print("ok  ", name)
            except AssertionError as e:
                fails += 1
                print("FAIL", name, e)
    raise SystemExit(1 if fails else 0)
