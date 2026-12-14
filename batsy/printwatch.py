"""The print's guardian: it watches the printer while it prints, tells you the moment something is clearly wrong, and acts by
itself ONLY when it is absolutely sure and acting cannot make things worse.

It never starts, resumes or cancels anything, and never writes to the serial port (the print's own sender does that). All it
can do on its own is PAUSE (the head parks; the heaters stay on; Resume puts the print back exactly where it was).

What it looks at (the printer's own numbers, nothing it has to guess from a picture):
  HEATER   the hotend / bed stays far below its target for minutes      -> alert at once; pause if it lasts 3 min (it's printing cold)
  STALL    the print's line counter stops while the heaters are at temp   -> alert (a stuck sender can't be paused: say so)
  LINK     the printer's USB link is gone while "printing"               -> alert
  The print's own sender also reports "stuck" / "lost": those are passed on in plain words.

"Absolutely sure" means the reading was bad for the whole confirmation window, on consecutive looks, with the heaters
expected to be at temperature (not while it is heating up, not while a long wait is normal). One good reading resets everything.
It does not judge pictures: a spaghetti-looking layer is for you to look at (the camera card), not for it to act on.
Turn the automatic pause off with  [printer] auto_pause = false  in config.toml.
"""
import logging
import threading
import time

log = logging.getLogger("batsy.printwatch")
LOOK = 5               # s between looks
HOT_DROP = 40          # deg C under target that counts as "lost the heat"
BED_DROP = 25
HOT_ALERT, HOT_PAUSE = 60, 180   # s the heat must stay lost
BED_ALERT = 180
STALL_ALERT = 240      # s without a single new line, heaters at temp
LINK_ALERT = 45


class Watch:
    def __init__(self):
        self.since: dict[str, float] = {}
        self.line, self.line_t = None, 0.0
        self.said: dict[str, float] = {}
        self.paused_by_me = False

    def look(self, st: dict, ss: dict, now: float) -> list[tuple[str, str, bool]]:
        """One look at the printer. st = printer state, ss = the sender's status. Returns [(kind, what, pause_now)]."""
        out: list[tuple[str, str, bool]] = []
        printing = bool(st.get("printing")) and not st.get("paused") and ss.get("state") in (None, "printing")
        if not printing:
            self.since.clear()
            self.line, self.line_t = None, now
            return out

        def bad(key: str, cond: bool) -> float:
            if cond:
                return now - self.since.setdefault(key, now)
            self.since.pop(key, None)
            return 0.0

        hot, ht = st.get("hotend"), st.get("hotend_target") or 0
        bed, bt = st.get("bed"), st.get("bed_target") or 0
        # heater: only meaningful when it is meant to be hot, and the print has really begun (a line counter moving)
        began = (ss.get("line") or 0) > 200
        h = bad("hot", began and ht >= 150 and hot is not None and hot < ht - HOT_DROP)
        if h >= HOT_ALERT:
            out.append(("heater", f"The hotend has been {ht - hot:.0f} degrees under its {ht:.0f} for {h / 60:.1f} minutes: it isn't heating", h >= HOT_PAUSE))
        # heater switched OFF in the middle of a print (the board restarted, or a drop and a blind resume): the gcode
        # wants it hot and nothing is heating it. This is the case the check above cannot see, because there is no target.
        mid = (ss.get("line") or 0) > 5000 and (ss.get("line") or 0) < (ss.get("total") or 0) - 30000
        o = bad("off", mid and ht == 0 and hot is not None and hot < 100)
        if o >= HOT_ALERT:
            out.append(("heater", f"The hotend is OFF ({hot:.0f} degrees, target 0) in the middle of the print, at line {ss.get('line')}. "
                                  f"It is moving with a cold nozzle and nothing is coming out. It probably restarted or lost its place", False))
        b = bad("bed", began and bt >= 40 and bed is not None and bed < bt - BED_DROP)
        if b >= BED_ALERT:
            out.append(("bed", f"The bed has been {bt - bed:.0f} degrees under its {bt:.0f} for {b / 60:.0f} minutes", False))
        # stall: the counter stands still while everything is hot
        line = ss.get("line")
        if line != self.line:
            self.line, self.line_t = line, now
        at_temp = (ht < 150 or (hot or 0) >= ht - 8) and (bt < 40 or (bed or 0) >= bt - 8)
        stalled = began and at_temp and now - self.line_t >= STALL_ALERT and not ss.get("lost")
        if bad("stall", stalled) >= 1:
            out.append(("stall", f"The print hasn't moved for {(now - self.line_t) / 60:.0f} minutes (stuck at line {line})", False))
        k = bad("link", not st.get("connected", True))
        if k >= LINK_ALERT:
            out.append(("link", "The printer's USB connection is gone while it is printing", False))
        if ss.get("stuck"):
            out.append(("stuck", ss.get("reason") or "The print can't carry on by itself", False))
        return out


def _say(w: Watch, app, kind: str, what: str) -> None:
    if time.time() - w.said.get(kind, 0) < 15 * 60:
        return
    w.said[kind] = time.time()
    log.warning("printwatch: %s: %s", kind, what)
    try:
        app.announce(f"Check the printer: {what}.", kind="print", force=True)
    except Exception:
        log.exception("printwatch announce")


def start(app) -> None:
    w = Watch()

    def loop():
        while True:
            time.sleep(LOOK)
            try:
                pr = getattr(app, "printer3d", None)
                if pr is None:
                    continue
                ss = pr._stream_status() if hasattr(pr, "_stream_status") else {}
                events = w.look(dict(pr.state), ss or {}, time.time())
                for kind, what, pause_now in events:
                    _say(w, app, kind, what)
                    if pause_now and not w.paused_by_me and app.cfg.get("printer.auto_pause", True) is not False:
                        w.paused_by_me = True
                        res = pr.pause()
                        log.warning("printwatch: paused the print (%s): %s", kind, res)
                        app.announce("I paused the print so it doesn't carry on cold. The head is parked and nothing is lost: "
                                     "fix the heater, then say resume.", kind="print", force=True)
                if not pr.state.get("printing"):
                    w.paused_by_me = False
            except Exception:
                log.exception("printwatch")

    threading.Thread(target=loop, daemon=True, name="printwatch").start()
    log.info("printwatch: guarding the printer")
