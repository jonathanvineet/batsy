"""Print a G-code file straight over USB (no copying to the printer's card), as its own process.

    python -m batsy.printstream <gcode> <job name>

It owns the printer's serial port for the whole print and doesn't depend on Batsy: Batsy restarting (it often does)
doesn't touch the print. The laptop is kept awake (systemd-inhibit, from printer3d). Every line goes numbered and
checksummed, one at a time, each acknowledged by the printer before the next ("Resend: N" goes back to N), with a
temperature check every few seconds.

Talks to Batsy through two small files in DATA_DIR:
  print_status.json   written every couple of seconds: state, line / total, temperatures, job, pid
  print_control       Batsy writes "pause", "resume" or "cancel"; this process acts on it and deletes it
"""
import json
import os
import re
import sys
import time
from pathlib import Path

from batsy.config import DATA_DIR

STATUS = DATA_DIR / "print_status.json"
CONTROL = DATA_DIR / "print_control"
TEMPS = re.compile(r"T:\s*([\d.]+)\s*/\s*([\d.]+).*?B:\s*([\d.]+)\s*/\s*([\d.]+)")


def _cs(s: str) -> int:
    c = 0
    for ch in s.encode():
        c ^= ch
    return c


class Stream:
    def __init__(self, gcode: Path, job: str):
        import serial

        self.lines = [ln for ln in (raw.split(";", 1)[0].strip()
                                    for raw in gcode.read_text(errors="replace").splitlines()) if ln]
        self.start = int(sys.argv[4]) if len(sys.argv) > 4 else 0  # carrying on a print from this line
        self.st = {"state": "starting", "job": job, "gcode": str(gcode), "line": self.start, "total": len(self.lines),
                   "started": time.time(), "pid": os.getpid(), "hotend": None, "hotend_target": 0, "bed": None,
                   "bed_target": 0, "error": None}
        port = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] else "/dev/ttyUSB0"
        self.link = _stable_name(port)  # its /dev/serial/by-id name: the ttyUSB number can change when it comes back
        self.ser = _open(port)
        self.saved_at = 0.0

    # --- talking ------------------------------------------------------------------------------------------
    def read(self) -> str:
        raw = self.ser.readline()
        line = raw.decode(errors="replace").strip()
        m = TEMPS.search(line)
        if m:
            self.st.update(hotend=float(m.group(1)), hotend_target=float(m.group(2)), bed=float(m.group(3)),
                           bed_target=float(m.group(4)))
        if line.startswith("Error") and "Line Number" not in line and "checksum" not in line.lower():
            self.st["error"] = line
        return line

    def send(self, n: int, cmd: str, timeout: float = 900) -> bool:
        """Send line n, wait for its "ok" (long waits are heating: the printer says "busy" meanwhile).
        False if it asked for an earlier line again (the caller goes back)."""
        body = f"N{n} {cmd}"
        self.ser.write(f"{body}*{_cs(body)}\n".encode())
        end, sent, busy = time.time() + timeout, time.time(), False
        while time.time() < end:
            line = self.read()
            self.save()
            if line.startswith("echo:busy"):
                busy = True  # heating or a long move: its "ok" comes later
            if not line:
                # the line got lost (the USB cable was pulled and put back, the printer still running): the printer
                # is quiet and not busy, so send it again. It says "Resend" for the next one if it had it already.
                if not busy and time.time() - sent > 20:
                    self.ser.write(f"{body}*{_cs(body)}\n".encode())
                    sent = time.time()
                continue
            m = re.match(r"(?:Resend|rs):?\s*(\d+)", line, re.I)
            if m:
                self.resend = int(m.group(1))
                if self.resend > n:  # it had this line after all (it wants the next): carry on
                    return True
                return False
            if line.startswith("ok"):
                return True
        raise OSError(f"the printer stopped answering at line {n}")

    def save(self, force: bool = False) -> None:
        if force or time.time() - self.saved_at > 2:
            self.saved_at = time.time()
            self.st["t"] = self.saved_at  # (how fresh it is: Batsy reads it from another machine, the HP)
            tmp = STATUS.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.st))
            tmp.replace(STATUS)

    # --- printing -----------------------------------------------------------------------------------------
    # --- the USB link dropping mid-print: paused, not failed; carried on from the same line when it's back ------------
    def _lost(self, n: int, i: int) -> int | None:
        """The cable dropped. Paused (Batsy and the phone show why), waiting up to 30 minutes for the printer to come
        back. Then: the same printer still where it was (it kept power, just the USB went) -> the next line number
        again; it restarted (position gone) -> None, it stays paused for you (printing on would put it in the air)."""
        import glob

        self.st.update(state="paused", lost=True, reason="The USB link to the printer dropped. Waiting for it to come back.")
        self.save(True)
        try:
            self.ser.close()
        except Exception:
            pass
        end = time.time() + 30 * 60
        while time.time() < end:
            time.sleep(3)
            dev = self.link if Path(self.link).exists() else next(iter(sorted(glob.glob("/dev/ttyUSB*"))), None)
            if not dev:
                continue
            try:
                self.ser = _open(dev)
                time.sleep(1.5)
                while self.ser.in_waiting:
                    self.read()
                pos = " ".join(self._raw("M114", 5))
            except Exception:
                continue
            if not pos:
                continue  # not answering yet
            zeros = re.search(r"Count X:\s*0\s+Y:\s*0\s+Z:\s*0\b", pos) or re.search(r"X:0\.00 Y:0\.00 Z:0\.00", pos)
            if zeros:  # the board restarted: no idea where the nozzle is any more
                self.st.update(reason=f"The printer restarted when the USB came back, so it lost its place at line {i}. "
                                      f"It can't carry on by itself: it needs you at the printer.")
                self.save(True)
                return None
            self._raw(f"M110 N{n - 1}", 5)  # its line numbers carry on from where we were
            self.st.update(state="printing", lost=False, reason=None)
            self.st["resumed_after_drop"] = self.st.get("resumed_after_drop", 0) + 1
            self.save(True)
            return n
        self.st.update(reason="The printer didn't come back within 30 minutes.")
        self.save(True)
        return None

    def run(self) -> None:
        time.sleep(0.5)
        while self.ser.in_waiting:
            self.read()
        self.ser.write(b"M110 N0\n")  # line numbers from 0
        t = time.time() + 3
        while time.time() < t and not self.read().startswith("ok"):
            pass
        self.st["state"] = "printing"
        self.save(True)
        n, i, last_temp = 1, self.start, time.time()
        while i < len(self.lines):
            if self._control():
                return
            if time.time() - last_temp > 5:  # temperatures for Batsy, between lines
                last_temp = time.time()
                try:
                    ok = self.send(n, "M105")
                except (OSError, ValueError) as e:
                    if "stopped answering" in str(e):
                        raise
                    back = self._lost(n, i)
                    if back is None:
                        self._stay_paused(i)
                        return
                    n = back
                    continue
                if not ok:
                    n, i = self._back(n, i)
                    continue
                n += 1
            self.resend = None
            try:
                sent = self.send(n, self.lines[i])
            except (OSError, ValueError) as e:  # (serial errors are OSErrors): the link, not the print
                if "stopped answering" in str(e):
                    raise
                back = self._lost(n, i)
                if back is None:
                    self._stay_paused(i)
                    return
                n = back
                continue
            if not sent:
                n, i = self._back(n, i)
                continue
            self._track(self.lines[i])
            n, i = n + 1, i + 1
            self.st["line"] = i
        self.st["state"] = "done"
        self.st["finished"] = time.time()
        self.save(True)

    def _stay_paused(self, i: int) -> None:
        """It couldn't carry on by itself: kept as paused at line i (not failed), so Batsy can say where and why."""
        self.st.update(state="paused", lost=True, line=i, stuck=True)
        self.save(True)
        while True:  # until Batsy says cancel (resume can't work from here: the printer lost its place)
            time.sleep(2)
            if CONTROL.exists():
                what = CONTROL.read_text().strip()
                CONTROL.unlink(missing_ok=True)
                if what == "cancel":
                    self.st.update(state="cancelled", finished=time.time())
                    self.save(True)
                    return
            self.save()

    def _back(self, n: int, i: int) -> tuple[int, int]:
        """The printer asked for line `resend` again: step back by the difference."""
        back = max(0, n - (self.resend or n))
        return n - back, max(0, i - back)

    def _control(self) -> bool:
        """Pause / resume / cancel from Batsy. True when the print is over (cancelled)."""
        if not CONTROL.exists():
            return False
        what = CONTROL.read_text().strip()
        CONTROL.unlink(missing_ok=True)
        if what == "pause":
            self.st["state"] = "paused"
            self.save(True)
            spot = self._park()
            while True:  # wait here; the printer finishes the moves it has and holds its temperatures
                time.sleep(0.5)
                while self.ser.in_waiting:
                    self.read()
                if CONTROL.exists():
                    nxt = CONTROL.read_text().strip()
                    CONTROL.unlink(missing_ok=True)
                    if nxt == "resume":
                        self._unpark(spot)
                        self.st["state"] = "printing"
                        self.save(True)
                        return False
                    if nxt == "cancel":
                        return self._cancel()
                self.save()
        if what == "cancel":
            return self._cancel()
        return False

    # --- pause: the head goes home (X and Y only: the bed, Z, never moves), and back exactly where it was ----------
    feed, e_mode, xyz_mode = 1500.0, "M83", "G90"

    def _track(self, line: str) -> None:
        """What the G-code has set so far, to put back after a pause: the feed rate and the positioning modes."""
        word = line.split(" ", 1)[0].upper()
        if word in ("G0", "G1"):
            m = re.search(r"\bF([\d.]+)", line, re.I)
            if m:
                self.feed = float(m.group(1))
        elif word in ("M82", "M83"):
            self.e_mode = word
        elif word in ("G90", "G91"):
            self.xyz_mode = word

    def _raw(self, cmd: str, timeout: float = 30) -> list[str]:
        """An unnumbered command and its answer (between numbered lines, like the cancel moves)."""
        self.ser.write((cmd + "\n").encode())
        got, end = [], time.time() + timeout
        while time.time() < end:
            line = self.read()
            if line:
                got.append(line)
            if line.startswith("ok"):
                break
        return got

    def _park(self) -> dict | None:
        """Finish the moves already sent, note where the nozzle is, pull the filament back a little and home X and Y.
        Z isn't touched: the bed stays exactly where it is."""
        try:
            self._raw("M400", 120)  # every move already queued, done
            pos = {}
            for line in self._raw("M114", 10):
                for k, v in re.findall(r"\b([XYZE]):(-?[\d.]+)", line):
                    pos.setdefault(k, float(v))
            if "X" not in pos or "Y" not in pos:
                return None
            for cmd in ("M83", "G1 E-1.5 F1800", "G28 X Y"):  # no ooze while it waits; the head to its corner
                self._raw(cmd, 60)
            return pos
        except Exception:
            return None

    def _unpark(self, pos: dict | None) -> None:
        """Back to exactly where it stopped, the filament pushed back, the feed rate and modes as the G-code had them."""
        if not pos:
            return
        for cmd in ("G90", f"G1 X{pos['X']:.3f} Y{pos['Y']:.3f} F6000", "M400", "M83", "G1 E1.5 F1800",
                    self.e_mode, self.xyz_mode, f"G1 F{self.feed:g}"):
            self._raw(cmd, 60)

    def _cancel(self) -> bool:
        for cmd in ("M104 S0", "M140 S0", "M107", "G91", "G1 Z10 F600", "G90", "G28 X Y", "M84"):
            self.ser.write((cmd + "\n").encode())
            t = time.time() + 30
            while time.time() < t and not self.read().startswith("ok"):
                pass
        self.st["state"] = "cancelled"
        self.st["finished"] = time.time()
        self.save(True)
        return True


def _stable_name(port: str) -> str:
    import glob

    for link in glob.glob("/dev/serial/by-id/*"):
        if os.path.realpath(link) == os.path.realpath(port):
            return link
    return port


def _open(port: str):
    """The serial port with DTR/RTS held low as it opens: reopening after a drop must not restart the printer."""
    import serial

    s = serial.Serial()
    s.port, s.baudrate, s.timeout = port, 115200, 0.5
    s.dtr = s.rts = False
    s.open()
    return s


def main() -> None:
    gcode, job = Path(sys.argv[1]), sys.argv[2]
    CONTROL.unlink(missing_ok=True)
    s = Stream(gcode, job)
    try:
        s.run()
    except Exception as e:
        s.st.update(state="failed", error=str(e), finished=time.time())
        s.save(True)
    finally:
        try:
            s.ser.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
