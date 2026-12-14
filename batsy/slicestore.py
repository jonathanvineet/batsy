"""One place that knows every slice: a small index (slices.db) of the G-code files Batsy has made.

Before, the app searched four folders for "*.paths.json" on every poll and read each G-code to find its time. Now a slice is
written down once, when it is made (slicer.slice_model, and the company's quote worker for a part), and everything that
shows or prints one (the Sliced card, the list, the preview, Print) reads this index. The files stay where they are.

  register(result, part_id)  a finished slice (the slicer's result)         recent(n)  newest first, one per company part
  attach(old_gcode, files, part_id)  the company kept it under its order       latest()   the current one
  touch(gcode)               "make this the current slice"                  backfill() slices that were made before this index
"""
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.slicestore")
DB = DATA_DIR / "slices.db"
_lock = threading.Lock()
_COLS = ("gcode", "title", "name", "preset", "paths", "preview", "time", "grams", "metres", "t", "part_id", "who")


def _con() -> sqlite3.Connection:
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE IF NOT EXISTS slices (gcode TEXT PRIMARY KEY, title TEXT, name TEXT, preset TEXT, paths TEXT, "
              "preview TEXT, time TEXT, grams REAL, metres REAL, t REAL, part_id INTEGER, who TEXT, hidden INTEGER DEFAULT 0)")
    return c


def estimates(gcode: Path) -> dict:
    """Time, grams and metres from the G-code's two ends (they are written at the top and the bottom: no need to read 300 MB)."""
    out: dict = {}
    try:
        size = gcode.stat().st_size
        with open(gcode, "rb") as f:
            head = f.read(20000).decode("utf-8", "replace")
            f.seek(max(0, size - 60000))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return out
    txt = tail + "\n" + head
    m = re.search(r"estimated printing time \(normal mode\)\s*=\s*([^\n]+)", txt)
    if m:
        out["time"] = m.group(1).strip()
    m = re.search(r"total filament used \[g\]\s*=\s*([\d.]+)|filament used \[g\]\s*=\s*([\d.]+)", txt)
    if m:
        out["grams"] = float(m.group(1) or m.group(2))
    m = re.search(r"filament used \[mm\]\s*=\s*([\d.]+)", txt)
    if m:
        out["metres"] = round(float(m.group(1)) / 1000, 1)
    return out


def register(r: dict, part_id: int | None = None, who: str = "") -> None:
    """A finished slice: the slicer's result (gcode, process, time, grams, metres, preview, paths, name)."""
    g = Path(r.get("gcode") or "")
    if not g.exists():
        return
    stem = g.stem
    name = (r.get("name") or stem.rpartition(" - ")[0] or stem).removesuffix(" turned").removesuffix(" laid").replace("_", " ")
    preset = r.get("process") or stem.rpartition(" - ")[2]
    est = {k: r.get(k) for k in ("time", "grams", "metres")} if r.get("time") else estimates(g)
    row = (str(g), f"{name} · {preset}", name, preset, r.get("paths"), r.get("preview"), est.get("time"), est.get("grams"),
           est.get("metres"), time.time(), part_id, who or g.parent.parent.name)
    with _lock, _con() as c:
        c.execute(f"INSERT OR REPLACE INTO slices ({','.join(_COLS)}, hidden) VALUES ({','.join('?' * len(_COLS))}, 0)", row)
        if part_id is not None:
            c.execute("UPDATE slices SET hidden = 1 WHERE part_id = ? AND gcode != ?", (part_id, str(g)))


def attach(old_gcode: str, files: dict, part_id: int, name: str) -> None:
    """The company moved a slice under its order (new file names) and it is that part's current slice: the earlier ones of the
    part drop out of the list."""
    with _lock, _con() as c:
        row = c.execute("SELECT * FROM slices WHERE gcode = ?", (str(old_gcode),)).fetchone()
        c.execute("DELETE FROM slices WHERE gcode = ?", (str(old_gcode),))
    r = dict(row) if row else {}
    r.update({k: v for k, v in files.items() if v})
    r["name"] = name
    register(r, part_id, "company")


def recent(n: int = 8) -> list[dict]:
    with _lock, _con() as c:
        rows = c.execute("SELECT * FROM slices WHERE hidden = 0 ORDER BY t DESC LIMIT ?", (n * 3,)).fetchall()
    out = []
    for r in rows:
        if Path(r["gcode"]).exists():
            out.append(dict(r))
        if len(out) >= n:
            break
    return out


def latest() -> dict | None:
    r = recent(1)
    return r[0] if r else None


def get(gcode: str) -> dict | None:
    with _lock, _con() as c:
        r = c.execute("SELECT * FROM slices WHERE gcode = ?", (gcode,)).fetchone()
    return dict(r) if r else None


def touch(gcode: str) -> None:
    with _lock, _con() as c:
        c.execute("UPDATE slices SET t = ?, hidden = 0 WHERE gcode = ?", (time.time(), gcode))


def backfill(inbox: Path | None = None) -> int:
    """Slices made before there was an index: the inbox's and the calibration "sliced" folders, and each company part's
    current slice. Only files not yet in the index are read."""
    from batsy import calib

    known = {r[0] for r in _con().execute("SELECT gcode FROM slices")}
    found = []
    folders = [*(inbox.glob("**/sliced/*.gcode") if inbox else []), *(calib.OUT / "sliced").glob("*.gcode")]
    for g in folders:
        if str(g) not in known and "old" not in g.parent.name:
            found.append((g, g.with_suffix(".paths.json"), g.with_suffix(".png"), None))
    try:
        from batsy.shop import db as shopdb

        for r in shopdb.q("SELECT p.id, p.name, p.slice FROM parts p JOIN orders o ON o.id = p.order_id WHERE p.slice IS NOT NULL"):
            sl = r["slice"] if isinstance(r["slice"], dict) else {}
            if sl.get("gcode") and sl["gcode"] not in known:
                found.append((Path(sl["gcode"]), Path(sl.get("paths") or ""), Path(sl.get("preview") or ""), (r["id"], r["name"], sl)))
    except Exception:
        log.exception("slicestore: the company's slices")
    n = 0
    for g, paths, png, part in sorted(found, key=lambda x: x[0].stat().st_mtime if x[0].exists() else 0):
        if not g.exists():
            continue
        res = {"gcode": str(g), "paths": str(paths) if paths.exists() else None, "preview": str(png) if png.exists() else None}
        if part:
            res.update(process=(part[2].get("process") or "").replace("(", "").replace(")", ""), name=part[1],
                       time=part[2].get("time"), grams=part[2].get("grams_plate"), metres=part[2].get("metres"))
        register(res, part[0] if part else None)
        with _lock, _con() as c:  # keep the file's own date, not "now"
            c.execute("UPDATE slices SET t = ? WHERE gcode = ?", (g.stat().st_mtime, str(g)))
        n += 1
    if n:
        log.info("slicestore: %d slices added to the index", n)
    return n
