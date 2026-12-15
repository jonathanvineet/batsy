"""Timelapse of the 3D print, taken by the camera Batsy already holds (the presence watcher).

One frame per layer while the printer is printing (a 300-layer print is a 10 s film), at
1280x720 (the watcher drops to 640x360 for the faces and signs as before). When the print ends the frames become
~/Batsy/timelapse/<job>.mp4 (ffmpeg, H.264, 60 fps) and the folder of pictures is removed.
  "start a timelapse" · "stop the timelapse" · "timelapse status": by hand; it also starts and stops by itself.
"""
import json
import logging
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.timelapse")
ROOT = Path.home() / "Batsy" / "timelapse"
STATE = DATA_DIR / "timelapse.json"
INTERVAL = 5          # s between frames, only when the G-code has no layer markers (else: one picture per layer)
FPS = 60
SETTLE = 2.0          # s after a layer starts before its picture (the head has moved on, the z-hop is done)
IDLE_STOP = 90        # s of "not printing" before a timelapse started by a print is finished (a poll blip isn't the end)
_lock = threading.Lock()
_last = {"t": 0.0, "idle": 0.0, "tick": 0.0, "layer": None, "since": 0.0, "shot": None, "poll": 0.0, "line": 0}
_layers = {"key": None, "lines": None}   # the G-code's line numbers where a layer starts (None while still being read)


_seen = {"t": 0.0, "v": None}


def active() -> dict | None:
    if time.time() - _seen["t"] < 0.5:  # the camera loop asks 30 times a second: the file is read twice a second
        return _seen["v"]
    try:
        v = json.loads(STATE.read_text())
    except (OSError, ValueError):
        v = None
    _seen.update(t=time.time(), v=v)
    return v


def _slug(job: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._ -]+", "", job or "print").strip()[:60] or "print"
    return f"{s} {time.strftime('%Y-%m-%d %H%M')}"


def start(job: str, manual: bool = False) -> str:
    with _lock:
        if active():
            return "A timelapse is already running."
        name = _slug(job)
        d = ROOT / name
        d.mkdir(parents=True, exist_ok=True)
        _seen["t"] = 0.0
        STATE.write_text(json.dumps({"dir": str(d), "name": name, "job": job, "manual": manual, "started": time.time()}))
        _last.update(t=0.0, idle=0.0, layer=None, shot=None)
    log.info("timelapse started: %s", d)
    return f"Timelapse started for {job}: one picture per layer."


def _scan(path: str, key) -> None:
    """Where each layer starts, counted the way the sender counts (G-code lines only, no comments or blanks)."""
    lines, zs, n, pend = [], [], 0, False
    try:
        with open(path, "rb") as f:
            for ln in f:
                if ln.startswith(b";LAYER_CHANGE"):
                    lines.append(n)
                    pend = True
                elif pend and ln.startswith(b";Z:"):
                    try:
                        zs.append(float(ln[3:].strip()))
                    except ValueError:
                        zs.append(0.0)
                    pend = False
                if ln.split(b";", 1)[0].strip():
                    n += 1
    except OSError:
        pass
    _layers.update(key=key, lines=lines, zs=zs)
    log.info("timelapse: %d layers in %s", len(lines), Path(path).name)


def info() -> dict | None:
    """For the cockpit: the layer now, how many there are, and the height now / at the top."""
    n = _layer_now()
    zs = _layers.get("zs") or []
    if not n or not zs:
        return None
    return {"n": n, "of": len(zs), "z": round(zs[min(n, len(zs)) - 1], 1), "zmax": round(zs[-1], 1)}


def _layer_now() -> int | None:
    """The layer being printed (1, 2, ...), or None when the G-code has no layer markers / isn't read yet."""
    now = time.time()
    if now - _last["poll"] >= 1.0:
        _last["poll"] = now
        try:
            ps = json.loads((DATA_DIR / "print_status.json").read_text())
            _last["line"] = int(ps.get("line") or 0)
            g = ps.get("gcode")
            if g:
                key = (g, Path(g).stat().st_mtime)
                if _layers["key"] != key:
                    _layers.update(key=key, lines=None)
                    threading.Thread(target=_scan, args=(g, key), daemon=True, name="timelapse-layers").start()
        except (OSError, ValueError):
            pass
    ls = _layers["lines"]
    if not ls:
        return None
    import bisect
    return bisect.bisect_right(ls, _last["line"])


def capture(frame) -> None:
    """Called by the camera watcher with every full-size picture: one per layer (one per INTERVAL without layer markers)."""
    st = active()
    now = time.time()
    if not st:
        return
    layer = _layer_now()
    if layer is not None:
        if layer < 1:
            return
        if layer != _last["layer"]:
            _last["layer"], _last["since"] = layer, now
        if _last["shot"] == layer or now - _last["since"] < SETTLE:
            return
    elif now - _last["t"] < INTERVAL:
        return
    import cv2

    d = Path(st["dir"])
    n = len(list(d.glob("f*.jpg"))) + 1
    if getattr(frame, "ndim", 0) == 2 and frame.shape[0] == 1:  # the camera's own JPEG bytes: written as they are
        frame.tofile(str(d / f"f{n:05d}.jpg"))
        _last["t"] = now
        _last["shot"] = layer
    elif cv2.imwrite(str(d / f"f{n:05d}.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 97]):
        _last["t"] = now
        _last["shot"] = layer


def frames() -> int:
    st = active()
    return len(list(Path(st["dir"]).glob("f*.jpg"))) if st else 0


def stop(wait: bool = False) -> str:
    with _lock:
        st = active()
        if not st:
            return "No timelapse is running."
        STATE.unlink(missing_ok=True)
        _seen["t"] = 0.0
    d = Path(st["dir"])
    n = len(list(d.glob("f*.jpg")))
    if n < 10:
        shutil.rmtree(d, ignore_errors=True)
        return f"The timelapse had only {n} pictures, so I made no video."
    out = ROOT / f"{st['name']}.mp4"

    def build():
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(d / "f%05d.jpg"),
                            "-vf", "deflicker=size=9:mode=am,hqdn3d=2:1.5:3:3,unsharp=5:5:0.7:5:5:0.0",
                            "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p",
                            "-movflags", "+faststart", str(out)], capture_output=True, text=True)
        if r.returncode == 0 and out.exists():
            shutil.rmtree(d, ignore_errors=True)
            log.info("timelapse ready: %s", out)
        else:
            log.warning("timelapse build failed (pictures kept in %s): %s", d, r.stderr[-300:])

    if wait:
        build()
    else:
        threading.Thread(target=build, daemon=True, name="timelapse-build").start()
    return f"Timelapse finished: {n} pictures, about {n // FPS + 1} seconds of film, saved as {out.name} in Batsy/timelapse."


def tick(app) -> None:
    """Every few seconds from the camera watcher: a print starts, a timelapse starts; it ends, the film is made."""
    now = time.time()
    if now - _last["tick"] < 5:
        return
    _last["tick"] = now
    pr = getattr(app, "printer3d", None)
    if pr is None:
        return
    printing = bool(pr.state.get("printing"))
    st = active()
    skip = STATE.with_name("timelapse_skip")
    if printing and not st:
        job = pr.state.get("job") or "print"
        if skip.exists() and skip.read_text().strip() == job:
            return  # "no timelapse for this one": Jonathan said so (the file goes with the next print's name)
        start(job)
    elif st and not st.get("manual"):
        if printing:
            _last["idle"] = 0.0
        else:
            _last["idle"] = _last["idle"] or now
            if now - _last["idle"] > IDLE_STOP:
                _last["idle"] = 0.0
                stop()


STARTW = re.compile(r"^(?:please )?(?:start|begin|take|record|make|film)(?: me)?(?: a| the)? time ?lapse(?: video)?(?: of (?:the |this )?(?:print|printer))?$")
STOPW = re.compile(r"^(?:please )?(?:stop|end|finish|save|done with)(?: the| my)? time ?lapse(?: video)?$")
STATUSW = re.compile(r"^(?:how is|how's|status of|where is|what about)(?: the| my)? time ?lapse(?: going)?$|^time ?lapse status$")


def handle(app, n: str) -> str | None:
    if STARTW.match(n):
        pr = getattr(app, "printer3d", None)
        job = (pr.state.get("job") if pr else None) or "print"
        return start(job, manual=not (pr and pr.state.get("printing")))
    if STOPW.match(n):
        return stop()
    if STATUSW.match(n):
        st = active()
        if not st:
            return "No timelapse is running."
        c = frames()
        return f"The timelapse of {st['job']} has {c} pictures so far, about {c // FPS + 1} seconds of film."
    return None
