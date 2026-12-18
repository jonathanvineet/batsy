"""The shape of the print that is running, for the cockpit's hologram: the outer walls of about 90 layers, thinned out, and where
each layer starts in the G-code (so progress can say which layer the nozzle is on). Read once from the G-code itself (any slicer
output with ;LAYER_CHANGE / ;TYPE: lines, resume files too) and kept in ~/.local/share/batsy/shapes/ keyed by file and time."""
import base64
import bisect
import json
import logging
import re
import threading
import time
from pathlib import Path

import numpy as np

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.printshape")
DIR = DATA_DIR / "shapes"
WALLS = ("outer wall", "overhang wall")
TARGET_LAYERS = 150       # slabs drawn (each is the model's outline at that layer)
MIN_STEP = 1.6            # mm between kept points on a wall
_busy: dict[str, float] = {}
_lock = threading.Lock()
_num = re.compile(r"([XYZEF])(-?\d*\.?\d+)")


def _cache(gcode: Path) -> Path:
    st = gcode.stat()
    return DIR / ("v3-" + re.sub(r"[^A-Za-z0-9]+", "_", gcode.stem)[:60] + f"-{int(st.st_mtime)}-{st.st_size}.json")


def build(gcode: Path) -> dict:
    """Read the G-code, return {layers, zs, starts, ring_layers, ring_z, rings(b64 int16 x1,y1,x2,y2), bbox, total}."""
    x = y = z = 0.0
    typ = ""
    layers: list[list[tuple]] = []    # per layer: outer wall segments (x1, y1, x2, y2)
    starts: list[int] = []
    zs: list[float] = []
    cur = None
    n = 0   # command lines (not comments, not blanks): what the printer's "line / total" counts
    with open(gcode, "r", errors="ignore") as f:
        for line in f:
            c = line[:1]
            if c == ";":
                if line.startswith(";LAYER_CHANGE"):
                    cur = []
                    layers.append(cur)
                    starts.append(n)
                    zs.append(z)
                elif line.startswith(";Z:") and zs:
                    try:
                        zs[-1] = float(line[3:])
                    except ValueError:
                        pass
                elif line.startswith(";TYPE:"):
                    typ = line[6:].strip().lower()
                continue
            if line.strip():
                n += 1
            if c != "G" or not (line.startswith("G1 ") or line.startswith("G0 ")):
                continue
            px, py = x, y
            has_e = False
            for k, v in _num.findall(line):
                if k == "X":
                    x = float(v)
                elif k == "Y":
                    y = float(v)
                elif k == "Z":
                    z = float(v)
                elif k == "E" and float(v) > 0:
                    has_e = True
            if has_e and cur is not None and typ in WALLS and (x != px or y != py):
                cur.append((px, py, x, y))
    if not layers:
        return {"layers": 0}
    # a few rings, evenly through the layers that have walls; thin each wall so a ring is a few hundred segments
    have = [i for i, L in enumerate(layers) if L]
    step = max(1, len(have) // TARGET_LAYERS)
    picked = have[::step]
    if have and have[-1] not in picked:
        picked.append(have[-1])
    allx = [s[0] for i in picked for s in layers[i]] + [s[2] for i in picked for s in layers[i]]
    ally = [s[1] for i in picked for s in layers[i]] + [s[3] for i in picked for s in layers[i]]
    bbox = [min(allx), max(allx), min(ally), max(ally), 0.0, max(zs)]
    ring_blocks, ring_layer, ring_len = [], [], []
    for i in picked:
        keep = []
        runs, run = [], []
        for sgm in layers[i]:   # runs of connected segments = the loops of the wall
            if run and (sgm[0], sgm[1]) != (run[-1][2], run[-1][3]):
                runs.append(run)
                run = []
            run.append(sgm)
        if run:
            runs.append(run)
        for run in runs:       # thin each loop: keep a point every MIN_STEP mm, always the first and the last, so it stays closed
            pts = [(run[0][0], run[0][1])] + [(q[2], q[3]) for q in run]
            kept = [pts[0]]
            for pt in pts[1:-1]:
                if (pt[0] - kept[-1][0]) ** 2 + (pt[1] - kept[-1][1]) ** 2 >= MIN_STEP ** 2:
                    kept.append(pt)
            kept.append(pts[-1])
            if len(kept) >= 3:
                keep += [(kept[j][0], kept[j][1], kept[j + 1][0], kept[j + 1][1]) for j in range(len(kept) - 1)]
        a = np.array(keep, dtype=np.float32).reshape(-1, 4)   # (a layer with no outline, such as a bare support layer, is an empty block)
        ring_blocks.append(a)
        ring_layer.append(i)
        ring_len.append(len(a))
    allr = np.concatenate(ring_blocks) if ring_blocks else np.zeros((0, 4), np.float32)
    q = np.round(allr * 20).astype(np.int16)    # 0.05 mm
    return {"layers": len(layers), "zs": [round(v, 2) for v in zs], "starts": starts, "total": n,
            "ring_layer": ring_layer, "ring_len": ring_len, "ring_z": [round(zs[i], 2) for i in ring_layer],
            "bbox": [round(v, 2) for v in bbox], "scale": 20, "segs": base64.b64encode(q.tobytes()).decode()}


def shape_for(gcode: str) -> dict:
    """The cached shape of this G-code, or {"building": True} while it is read in the background."""
    g = Path(gcode)
    if not g.is_file():
        return {}
    try:
        c = _cache(g)
    except OSError:
        return {}
    if c.is_file():
        try:
            return json.loads(c.read_text())
        except ValueError:
            pass
    with _lock:
        if str(c) in _busy and time.time() - _busy[str(c)] < 900:
            return {"building": True}
        _busy[str(c)] = time.time()

    def work():
        try:
            DIR.mkdir(parents=True, exist_ok=True)
            t0 = time.time()
            d = build(g)
            c.write_text(json.dumps(d))
            log.info("printshape: %s -> %d layers, %d rings in %.0f s", g.name, d.get("layers", 0), len(d.get("ring_layer", [])), time.time() - t0)
        except Exception:
            log.exception("printshape build")
        finally:
            _busy.pop(str(c), None)

    threading.Thread(target=work, daemon=True, name="printshape").start()
    return {"building": True}


def layer_at(shape: dict, line: int) -> int:
    """Which layer (0-based) the nozzle is on when it is at this line of the G-code."""
    return max(0, bisect.bisect_right(shape.get("starts") or [0], line) - 1)


ANGLE = DATA_DIR / "holo.json"


def tilt() -> float:
    """The hologram's camera height in degrees (0 = level with the model, 90 = straight down), one setting for every screen."""
    try:
        return max(-60.0, min(88.0, float(json.loads(ANGLE.read_text()).get("tilt", 25))))
    except (OSError, ValueError, TypeError):
        return 25.0


def set_tilt(deg: float) -> float:
    deg = max(-60.0, min(88.0, float(deg)))
    ANGLE.write_text(json.dumps({"tilt": deg}))
    return deg


def current(full: bool = False) -> dict:
    out = _current(full)
    out["tilt"] = tilt()
    return out


def _current(full: bool = False) -> dict:
    """The print that is running (or the last one finished) for a screen: {state, key, line, total, layer, layers[, shape]}.
    {"state": ..., "building": True} while its G-code is still being read."""
    try:
        st = json.loads((DATA_DIR / "print_status.json").read_text())
    except (OSError, ValueError):
        return {"state": "idle"}
    if st.get("state") not in ("printing", "paused", "starting", "done") or not st.get("gcode"):
        return {"state": st.get("state", "idle")}
    shape = shape_for(st["gcode"])
    key = Path(st["gcode"]).name
    if shape.get("building") or not shape.get("layers"):
        return {"state": st["state"], "building": bool(shape.get("building")), "key": key}
    out = {"state": st["state"], "key": key, "line": st.get("line", 0), "total": st.get("total", 0),
           "layer": layer_at(shape, int(st.get("line", 0))), "layers": shape["layers"]}
    if full:
        out["shape"] = shape
    return out
