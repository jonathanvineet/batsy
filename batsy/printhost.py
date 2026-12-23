"""The printer plugged into the HP (10.10.10.4) instead of this laptop: the HP streams the prints, so a print carries
on whatever the laptop does (heat, restarts, a sleep). Batsy here still slices, starts, watches and controls them.

  url()               the printer's serial line through the HP's bridge (printhost/bridge.py), for Batsy's usual
                      commands while it's idle (temperatures, preheat, filament)
  start(gcode, job)   copy the G-code to the HP and start batsy.printstream there
  control(what)       pause / resume / cancel, to the streamer on the HP
  mirror()            keeps DATA_DIR/print_status.json a copy of the HP's, so everything else reads it as before

Set in config [printhost] host = "jonathan@10.10.10.4" (empty: the printer is on this laptop, as before).
"""
import json
import logging
import shlex
import subprocess
import threading
import time
from pathlib import Path

from batsy.config import DATA_DIR, Config

log = logging.getLogger("batsy.printhost")
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ControlMaster=auto",
       "-o", "ControlPath=~/.ssh/cm-batsy-%r@%h", "-o", "ControlPersist=600"]
_cfg = None


def _get(key: str):
    global _cfg
    _cfg = _cfg or Config.load()
    try:
        return _cfg.get(f"printhost.{key}")
    except (KeyError, TypeError):
        return None


def enabled() -> bool:
    return bool(_get("host"))


def url() -> str:
    return _get("bridge") or "socket://10.10.10.4:8771"


def _ssh(cmd: str, timeout: float = 20) -> subprocess.CompletedProcess:
    return subprocess.run([*SSH, _get("host"), cmd], capture_output=True, text=True, timeout=timeout)


def start(gcode: Path, job: str, start_line: int = 0) -> str | None:
    """The print, streamed by the HP. None when it started, else what went wrong."""
    host, remote = _get("host"), f"batsy-print/jobs/{gcode.name}"
    try:
        cp = subprocess.run(["scp", "-q", *SSH[1:], str(gcode), f"{host}:{remote}"], capture_output=True, text=True,
                            timeout=300)
        if cp.returncode:
            return f"couldn't copy it to the HP ({cp.stderr.strip()[:120]})"
        # (the HP never sleeps: sleep.target is masked there; "idle" is the only lock it gives over ssh)
        run = (f"cd ~/batsy-print && rm -f data/print_status.json data/print_control && "
               f"dev=$(readlink -f /dev/serial/by-id/*1a86* 2>/dev/null | head -1); dev=${{dev:-/dev/ttyUSB0}}; "
               f"nohup setsid systemd-inhibit --what=idle --who=Batsy "
               f"--why={shlex.quote('Printing ' + job)} --mode=block python3 -m batsy.printstream "
               f"{shlex.quote('jobs/' + gcode.name)} {shlex.quote(job)} \"$dev\" "
               f"{start_line or ''} >> data/printstream.log 2>&1 < /dev/null &")
        cp = _ssh(run)
        if cp.returncode:
            return f"the HP didn't start it ({cp.stderr.strip()[:120]})"
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"the HP isn't answering ({e})"
    log.info("printing %s on the HP", job)
    return None


def control(what: str) -> None:
    _ssh(f"echo {shlex.quote(what)} > ~/batsy-print/data/print_control", timeout=10)


def alive(st: dict) -> bool:
    """A print the HP is streaming right now (its status is fresh)."""
    return st.get("state") in ("printing", "paused", "starting") and time.time() - (st.get("t") or 0) < 30


def verify(st: dict) -> bool | None:
    """Ask the HP itself whether the print's process is alive: True / False, or None when the HP can't be reached right now
    (a flaky link is not a dead print: it marked a healthy print "failed" three times at 22:40 on 2026-12-21)."""
    try:
        pid = int(st.get("pid"))
    except (TypeError, ValueError):
        return None
    try:
        cp = _ssh(f"kill -0 {pid} 2>/dev/null && echo alive || echo dead", timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if cp.returncode != 0:
        return None
    out = (cp.stdout or "").strip()
    return True if out == "alive" else False if out == "dead" else None


def mirror() -> None:
    """Every 2 s: the HP's print status into this laptop's (with the G-code path as it is here)."""
    from batsy import printstream

    last = None
    while True:
        try:
            cp = _ssh("cat ~/batsy-print/data/print_status.json 2>/dev/null", timeout=10)
            if cp.returncode == 0 and cp.stdout.strip() and cp.stdout != last:
                last = cp.stdout
                st = json.loads(cp.stdout)
                if st.get("gcode"):
                    st["gcode"] = str(DATA_DIR / "prints" / Path(st["gcode"]).name)
                tmp = printstream.STATUS.with_suffix(".tmp")
                tmp.write_text(json.dumps(st))
                tmp.replace(printstream.STATUS)
        except (OSError, ValueError, subprocess.TimeoutExpired) as e:
            log.debug("mirror: %s", e)
        time.sleep(2)


def start_mirror() -> None:
    _stop_local_streams()
    threading.Thread(target=mirror, daemon=True, name="printhost-mirror").start()


def _stop_local_streams() -> None:
    """A print streamer still running on this laptop (from before the printer moved to the HP) waits for a printer
    that isn't here, keeps overwriting the status with "paused" (the cockpit showed "not connected"), and would fight
    the HP's print if the cable came back. With the printer on the HP there's nothing for it to do."""
    import os
    import signal

    if any(Path("/dev").glob("ttyUSB*")) or any(Path("/dev").glob("ttyACM*")):
        # this machine HAS the printer's cable (the HP: the standby Batsy that starts while the laptop is down): the streamer
        # here is the one printing. It killed a print at 21:59 on 2026-12-21 (the standby "stopped the old streamer").
        return
    for d in Path("/proc").iterdir():
        if not d.name.isdigit() or int(d.name) == os.getpid():
            continue
        try:
            cmd = (d / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if b"batsy.printstream" in cmd and any(b"python" in c for c in cmd[:1]):
            log.info("stopping the old print streamer on this laptop (pid %s): the HP prints now", d.name)
            try:
                os.kill(int(d.name), signal.SIGTERM)
            except OSError:
                pass
