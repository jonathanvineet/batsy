"""The HP stands in for the laptop: if Batsy on the laptop stops answering, the HP runs Batsy until it's back.

Runs ON THE HP (batsy-failover.service, a user service that starts at boot without a login). Standard library only,
so it works before anything is restored.

  every 20 s   is Batsy on the laptop answering? (its app page on 8765, over the cable and over the LAN)
  3 min down   take over: the newest snapshot (restic, hourly) restored into place, then every database replaced
               by its live copy (litestream, about a second behind the laptop), then Batsy started here
               (batsy-standby.service, with config.jonathanlen.toml: no screen, no microphone needed). A phone
               notification says so. The ACTIVE file marks it.
  laptop back  the laptop's Batsy sees ACTIVE before it starts (batsy/durable.py reclaim): it stops Batsy here,
               copies everything done here back home, and removes ACTIVE. Only then does it carry on.

  python3 -m batsy.failover            the watchdog (forever)
  python3 -m batsy.failover status     what it sees
  python3 -m batsy.failover takeover   stand in now (for a test)
"""
import datetime as dt
import json
import logging
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
STANDBY = HOME / "batsy-standby"
ACTIVE = STANDBY / "ACTIVE"
STATE = STANDBY / "failover.json"
LOG = STANDBY / "failover.log"
BIN = HOME / ".local" / "bin"
DATA = HOME / ".local" / "share" / "batsy"
LAPTOP = ["http://10.10.10.2:8765/app/", "http://192.168.31.16:8765/app/"]
EVERY = 20  # seconds between checks
DOWN_FOR = 180  # seconds of silence before the HP takes over
COOLDOWN = 600  # after handing back, give the laptop this long before standing in again

log = logging.getLogger("batsy.failover")


def laptop_up() -> bool:
    for url in LAPTOP:
        try:
            with urllib.request.urlopen(url, timeout=8) as r:
                if r.status < 500:
                    return True
        except Exception:
            continue
    return False


def _run(argv: list[str], timeout: int = 1800, env: dict | None = None) -> subprocess.CompletedProcess:
    log.info("$ %s", " ".join(argv))
    r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env)
    if r.returncode:
        log.warning("  -> %s: %s", r.returncode, (r.stderr or r.stdout).strip()[-400:])
    return r


def takeover() -> bool:
    log.warning("the laptop's Batsy hasn't answered for %d s: standing in", DOWN_FOR)
    STANDBY.mkdir(exist_ok=True)
    ACTIVE.write_text(json.dumps({"since": time.time(), "at": dt.datetime.now().isoformat(timespec="seconds")}))
    env = {**os.environ, "RESTIC_REPOSITORY": str(STANDBY / "restic"), "RESTIC_PASSWORD_FILE": str(STANDBY / "restic.pass")}
    # 1. the newest snapshot: config, data, ~/Batsy, the source (as the laptop had it, same paths: same user)
    _run([str(BIN / "restic"), "unlock"], env=env, timeout=120)
    r = _run([str(BIN / "restic"), "restore", "latest", "--target", "/", "--tag", "batsy",
              "--exclude", str(HOME / ".config/batsy/config.jonathanlen.toml")], env=env)
    if r.returncode:
        log.error("no snapshot could be restored; starting on whatever is here")
    # 2. every database from its live copy (seconds old), else the snapshot's consistent copy
    replicas = STANDBY / "litestream"
    for rep in sorted(replicas.rglob("*.db")) if replicas.exists() else []:
        if not rep.is_dir():
            continue
        rel = rep.relative_to(replicas)
        out = DATA / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".restoring")
        tmp.unlink(missing_ok=True)
        r = _run([str(BIN / "litestream"), "restore", "-o", str(tmp), f"file://{rep}"], timeout=600)
        if r.returncode == 0 and tmp.exists():
            for f in (out, Path(str(out) + "-wal"), Path(str(out) + "-shm")):
                f.unlink(missing_ok=True)
            os.replace(tmp, out)
            log.info("  %s: live copy", rel)
        else:
            snap = DATA / ".snapshot" / rel
            if snap.exists():
                shutil.copy2(snap, out)
                log.info("  %s: from the hourly snapshot", rel)
    # 2b. the Brain from its 5-minute mirror (fresher than the hourly snapshot)
    mirror = STANDBY / "brain"
    if mirror.exists() and any(mirror.rglob("*.md")):
        _run(["rsync", "-a", "--exclude", ".versions", f"{mirror}/", f"{HOME / 'Batsy' / 'Brain'}/"], timeout=600)
        log.info("  Brain: from the 5-minute mirror")
    # 3. Batsy, here
    _run(["systemctl", "--user", "start", "batsy-standby.service"], timeout=60)
    _notify("The HP is running Batsy", "The laptop stopped answering. The HP took over with the latest data; "
            "everything moves back when the laptop's Batsy starts again.")
    return True


def stand_down(why: str) -> None:
    log.info("standing down (%s)", why)
    _run(["systemctl", "--user", "stop", "batsy-standby.service"], timeout=60)


def _notify(title: str, body: str) -> None:
    py = DATA / "venv" / "bin" / "python"
    code = ("from batsy import push; push.notify(%r, %r, tag='batsy-failover')" % (title, body))
    try:
        subprocess.run([str(py), "-c", code], capture_output=True, timeout=60, cwd=str(HOME / "batsy"))
    except Exception:
        pass


def _save(st: dict) -> None:
    STATE.write_text(json.dumps(st, indent=1))


def watch() -> None:
    down_since = None
    handed_back_at = 0.0
    while True:
        up = laptop_up()
        now = time.time()
        active = ACTIVE.exists()
        st = {"t": now, "laptop_up": up, "active": active, "down_since": down_since}
        if up:
            down_since = None
            if active:
                # the laptop answers while we still run: its Batsy reclaims before starting, so this is the
                # moment between; if ACTIVE is still here after 5 min, the laptop couldn't reach us: say so.
                pass
            elif subprocess.run(["systemctl", "--user", "is-active", "-q", "batsy-standby.service"]).returncode == 0:
                stand_down("the laptop took Batsy back")
                handed_back_at = now
        else:
            down_since = down_since or now
            if not active and now - down_since >= DOWN_FOR and now - handed_back_at >= COOLDOWN:
                try:
                    takeover()
                except Exception:
                    log.exception("takeover failed")
        _save(st)
        time.sleep(EVERY)


def main() -> None:
    STANDBY.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s failover %(levelname)s: %(message)s",
                        handlers=[logging.FileHandler(LOG), logging.StreamHandler()])
    what = sys.argv[1] if len(sys.argv) > 1 else "watch"
    if what == "takeover":
        takeover()
    elif what == "status":
        print(json.dumps({"laptop_up": laptop_up(), "active": ACTIVE.exists(),
                          "state": json.loads(STATE.read_text()) if STATE.exists() else None}, indent=1))
    else:
        watch()


if __name__ == "__main__":
    main()
