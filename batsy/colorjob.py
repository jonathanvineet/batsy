"""Colour 3MF jobs: read a multi-colour 3MF, show it, slice it for the company's colour printer (a Bambu Lab P1S with
an AMS) and say what it costs in plastic and time, so a quote can be made without owning that printer.

  parse(path)          the colour parts of a 3MF: [{name, color "#rrggbb", verts (n,3) mm, faces (m,3)}] (units, build
                       transforms and components honoured), plus the title
  analyze(path)        what the job is: colours, size, volume and plastic per colour (solid, an upper bound)
  viewer_json(path)    the same parts as a light mesh for the 3D viewer (/app/color.html): every colour its own mesh
  slice(path, ...)     OrcaSlicer on the P1S: real time and grams per colour, with the colour-change waste, as a dict
  save_upload(...)     a 3MF/STL that came in over WhatsApp, kept under shop/files/wa-inbox/<date>/

The printer's own settings come from OrcaSlicer's Bambu profiles (kept under orca-profiles/profiles/BBL): the P1S 0.4 mm
nozzle, the 0.20 mm Standard process and Bambu PLA Basic for every colour. A 3MF made in Bambu Studio carries no gcode, so
the slice here is what tells the real print time.
"""
import base64
import json
import logging
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.colorjob")
INBOX = DATA_DIR / "shop" / "files" / "wa-inbox"
UNITS = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}
PLA_DENSITY = 1.24  # g/cm3
MACHINE, PROCESS, FILAMENT = "Bambu Lab P1S 0.4 nozzle", "0.20mm Standard @BBL X1C", "Bambu PLA Basic @BBL X1C"
BED = (256.0, 256.0)
MODEL_KINDS = (".3mf", ".stl", ".obj", ".step", ".stp")
_lock = None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _matrix(text: str | None) -> np.ndarray:
    v = [float(x) for x in (text or "").split()]
    m = np.eye(4)
    if len(v) == 12:
        m[:3, :3] = np.array(v[:9]).reshape(3, 3).T
        m[:3, 3] = v[9:]
    return m


def _hex(c: str | None) -> str:
    c = (c or "").lstrip("#")
    return "#" + (c[:6].lower() if len(c) >= 6 else "cccccc")


# --- reading ------------------------------------------------------------------------------------------------------
def parse(path: Path) -> dict:
    """The colour parts of a 3MF, in mm, placed as the build says."""
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("3D/3dmodel.model"))
    unit = UNITS.get(root.get("unit", "millimeter"), 1.0)
    title = next((m.text for m in root if _local(m.tag) == "metadata" and m.get("name") == "Title"), "") or Path(path).stem
    res = next(e for e in root if _local(e.tag) == "resources")
    colors: dict[str, list[tuple[str, str]]] = {}  # basematerials id -> [(name, color)]
    objects: dict[str, dict] = {}
    for e in res:
        kind = _local(e.tag)
        if kind == "basematerials":
            colors[e.get("id")] = [(b.get("name") or "", _hex(b.get("displaycolor"))) for b in e if _local(b.tag) == "base"]
        elif kind == "object":
            o = {"name": e.get("name") or f"object {e.get('id')}", "pid": e.get("pid"), "pindex": int(e.get("pindex") or 0), "comps": []}
            for c in e.iter():
                t = _local(c.tag)
                if t == "mesh":
                    vs = [(float(v.get("x")), float(v.get("y")), float(v.get("z"))) for v in c.iter() if _local(v.tag) == "vertex"]
                    fs = [(int(f.get("v1")), int(f.get("v2")), int(f.get("v3"))) for f in c.iter() if _local(f.tag) == "triangle"]
                    o["verts"], o["faces"] = np.array(vs, float), np.array(fs, int)
                elif t == "component":
                    o["comps"].append((c.get("objectid"), _matrix(c.get("transform"))))
            objects[e.get("id")] = o
    build = next((e for e in root if _local(e.tag) == "build"), None)
    items = [(i.get("objectid"), _matrix(i.get("transform"))) for i in (build or []) if _local(i.tag) == "item" and i.get("printable") != "0"]
    parts: list[dict] = []

    def emit(oid: str, m: np.ndarray, depth: int = 0) -> None:
        o = objects.get(oid)
        if not o or depth > 6:
            return
        if "verts" in o and len(o["faces"]):
            v = o["verts"] @ m[:3, :3].T + m[:3, 3]
            col = (colors.get(o["pid"]) or [("", "#cccccc")] * (o["pindex"] + 1))[min(o["pindex"], len(colors.get(o["pid"]) or [0]) - 1)]
            parts.append({"name": o["name"] if o["name"] != title else col[0], "color": col[1], "verts": v * unit, "faces": o["faces"]})
        for cid, cm in o["comps"]:
            emit(cid, m @ cm, depth + 1)

    for oid, m in items or [(k, np.eye(4)) for k in objects]:
        emit(oid, m)
    if not parts:
        raise ValueError("there is no model in that 3MF")
    return {"title": title, "parts": parts}


def _volume(v: np.ndarray, f: np.ndarray) -> float:
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    return abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6.0)  # mm3


def analyze(path: Path) -> dict:
    d = parse(path)
    allv = np.vstack([p["verts"] for p in d["parts"]])
    lo, hi = allv.min(axis=0), allv.max(axis=0)
    out = []
    for p in d["parts"]:
        vol = _volume(p["verts"], p["faces"]) / 1000.0  # cm3
        out.append({"name": p["name"], "color": p["color"], "triangles": int(len(p["faces"])), "volume_cm3": round(vol, 2),
                    "solid_grams": round(vol * PLA_DENSITY, 1)})
    size = [round(float(x), 1) for x in hi - lo]
    return {"title": d["title"], "colors": len({p["color"] for p in d["parts"]}), "parts": out, "size_mm": size,
            "fits_p1s": bool(size[0] <= BED[0] and size[1] <= BED[1]),
            "triangles": sum(p["triangles"] for p in out)}


def viewer_json(path: Path, max_faces: int = 60000) -> dict:
    """Light meshes for the viewer: each colour its own positions/indices (base64), thinned if it is huge."""
    d = parse(path)
    allv = np.vstack([p["verts"] for p in d["parts"]])
    lo, hi = allv.min(axis=0), allv.max(axis=0)
    total = sum(len(p["faces"]) for p in d["parts"])
    step = max(1, int(np.ceil(total / max_faces)))
    parts = []
    for p in d["parts"]:
        f = p["faces"][::step]
        used, inv = np.unique(f.ravel(), return_inverse=True)
        v = (p["verts"][used] - (lo + hi) / 2).astype(np.float32)
        parts.append({"name": p["name"], "color": p["color"], "positions": base64.b64encode(v.tobytes()).decode(),
                      "indices": base64.b64encode(inv.astype(np.uint32).tobytes()).decode(), "faces": int(len(f))})
    return {"title": d["title"], "size_mm": [round(float(x), 1) for x in hi - lo], "thinned_by": step, "parts": parts}


# --- a clean Bambu-style 3MF for the slicer ------------------------------------------------------------------------
def fit_copies(parts: list[dict], gap: float = 5.0) -> tuple[int, int, int]:
    """How many copies fit one P1S plate in a grid (its 60 mm wide prime tower takes the back-left corner): (n, columns, rows)."""
    allv = np.vstack([p["verts"] for p in parts])
    w, h = (allv.max(axis=0) - allv.min(axis=0))[:2]
    usable_w, usable_h = BED[0] - 20, BED[1] - 80
    cols, rows = max(1, int((usable_w + gap) // (w + gap))), max(1, int((usable_h + gap) // (h + gap)))
    return cols * rows, cols, rows


def write_bambu(parts: list[dict], title: str, out: Path, copies: int = 1) -> list[str]:
    """One object made of the colour parts, each part assigned its own filament (1, 2, 3...), centred on the P1S bed.
    Returns the colours in filament order."""
    allv = np.vstack([p["verts"] for p in parts])
    lo, hi = allv.min(axis=0), allv.max(axis=0)
    shift = np.array([BED[0] / 2 - (lo[0] + hi[0]) / 2, BED[1] / 2 - (lo[1] + hi[1]) / 2, -lo[2]])
    n, cols, rows = fit_copies(parts) if copies > 1 else (1, 1, 1)
    copies = max(1, min(copies, n))
    w, h = (hi - lo)[:2]
    gap = 5.0
    origin = np.array([10 + (BED[0] - 20 - (cols * w + (cols - 1) * gap)) / 2 + w / 2, 70 + (BED[1] - 80 - (rows * h + (rows - 1) * gap)) / 2 + h / 2, 0.0])
    offs = [(0.0, 0.0, 0.0)] if copies == 1 else [(origin[0] + (i % cols) * (w + gap) - BED[0] / 2, origin[1] + (i // cols) * (h + gap) - BED[1] / 2, 0.0) for i in range(copies)]
    order: list[str] = []
    for p in parts:
        if p["color"] not in order:
            order.append(p["color"])
    objs, comps, cfg = [], [], []
    for i, p in enumerate(parts, 1):
        v = p["verts"] + shift
        verts = "".join(f'<vertex x="{x:.4f}" y="{y:.4f}" z="{z:.4f}"/>' for x, y, z in v)
        tris = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in p["faces"])
        objs.append(f'<object id="{i}" type="model" name="{_esc(p["name"])}"><mesh><vertices>{verts}</vertices><triangles>{tris}</triangles></mesh></object>')
        comps.append(f'<component objectid="{i}"/>')
        cfg.append(f'<part id="{i}" subtype="normal_part"><metadata key="name" value="{_esc(p["name"])}"/>'
                   f'<metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>'
                   f'<metadata key="extruder" value="{order.index(p["color"]) + 1}"/></part>')
    aid = len(parts) + 1
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:BambuStudio="http://schemas.bambulab.com/package/2021">'
             f'<metadata name="Application">BambuStudio-02.00.00.00</metadata><metadata name="BambuStudio:3mfVersion">1</metadata>'
             f'<metadata name="Title">{_esc(title)}</metadata><resources>{"".join(objs)}'
             f'<object id="{aid}" type="model"><components>{"".join(comps)}</components></object></resources>'
             f'<build>{"".join(f"<item objectid=\"{aid}\" transform=\"1 0 0 0 1 0 0 0 1 {o[0]:.3f} {o[1]:.3f} 0\" printable=\"1\"/>" for o in offs)}</build></model>')
    settings = ('<?xml version="1.0" encoding="UTF-8"?>\n<config>'
                f'<object id="{aid}"><metadata key="name" value="{_esc(title)}"/><metadata key="extruder" value="1"/>{"".join(cfg)}</object>'
                f'<plate><metadata key="plater_id" value="1"/><metadata key="plater_name" value=""/><metadata key="locked" value="false"/>'
                f'{"".join(f"<model_instance><metadata key=\"object_id\" value=\"{aid}\"/><metadata key=\"instance_id\" value=\"{k}\"/></model_instance>" for k in range(len(offs)))}</plate></config>')
    ctypes = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
              '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
              '<Default Extension="config" ContentType="text/xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ctypes)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", model)
        z.writestr("Metadata/model_settings.config", settings)
    return order


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


# --- slicing ------------------------------------------------------------------------------------------------------
def _gcode_numbers(g: Path) -> dict:
    """Time and plastic from the gcode's own header/footer comments."""
    head = g.read_text(errors="replace")
    txt = head[:200000] + head[-60000:]
    out: dict = {}
    m = re.search(r"total estimated time: (?:(\d+)d )?(?:(\d+)h )?(?:(\d+)m )?(?:(\d+)s)?", txt)
    if m:
        d, h, mi, s = (int(x or 0) for x in m.groups())
        out["hours"] = round(d * 24 + h + mi / 60 + s / 3600, 2)
        out["time"] = " ".join(x for x in (f"{d}d" if d else "", f"{h}h" if h else "", f"{mi}m" if mi else "") if x) or f"{s}s"
    m = re.search(r"filament used \[g\] = ([\d., ]+)", txt)
    if m:
        out["grams_each"] = [float(x) for x in m.group(1).replace(" ", "").split(",") if x]
    m = re.search(r"total filament used \[g\] = ([\d.]+)", txt)
    out["grams"] = float(m.group(1)) if m else round(sum(out.get("grams_each", [])), 2)
    m = re.search(r"total layer number: (\d+)", txt)
    if m:
        out["layers"] = int(m.group(1))
    out["changes"] = len(re.findall(r"^M620 S\d+", head, re.M)) or len(re.findall(r"^T\d+\b", head, re.M))
    return out


def slice(path: Path, quantity: int = 1, label: str = "colour", per_plate: int = 1) -> dict:
    """OrcaSlicer on the P1S for a 3MF (or the first model in the file given). The slice's time and plastic per colour."""
    from batsy import slicer

    cmd = slicer.command()
    if not cmd:
        raise ValueError("OrcaSlicer isn't installed.")
    machine, process, filament = (slicer._find(k, n) for k, n in (("machine", MACHINE), ("process", PROCESS), ("filament", FILAMENT)))
    if not (machine and process and filament):
        raise ValueError("I don't have the Bambu P1S profiles (orca-profiles/profiles/BBL).")
    path = Path(path)
    st = path.stat()
    key = f"{st.st_size}-{int(st.st_mtime)}-{per_plate}-{MACHINE}-{PROCESS}-{FILAMENT}-v1"
    cache = path.parent / "sliced" / f"{path.stem} - P1S {label}.json"
    try:  # the same file with the same settings was sliced before: its numbers are still right, so no second slice
        hit = json.loads(cache.read_text())
        if hit.get("key") == key and Path(hit["res"]["gcode"]).exists():
            return _with_quantity(hit["res"], quantity, per_plate)
    except (OSError, ValueError, KeyError):
        pass
    d = parse(path)
    work = DATA_DIR / "colorjob-work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    fits = fit_copies(d["parts"])[0]
    per_plate = max(1, min(per_plate, fits))
    colours = write_bambu(d["parts"], d["title"], work / "plate.3mf", copies=per_plate)
    printer = slicer.flatten(json.loads(machine.read_text()), "machine")
    proc = slicer.flatten(json.loads(process.read_text()), "process")
    fil = slicer.flatten(json.loads(filament.read_text()), "filament")
    for cfg in (printer, proc, fil):
        for k in ("compatible_printers", "compatible_printers_condition", "compatible_prints", "compatible_prints_condition"):
            cfg.pop(k, None)
    (work / "machine.json").write_text(json.dumps({**printer, "type": "machine"}))
    (work / "process.json").write_text(json.dumps({**proc, "type": "process", "enable_arc_fitting": ["0"]}))
    fl = []
    for i, c in enumerate(colours):
        f = {**fil, "filament_colour": [c], "default_filament_colour": [c], "type": "filament", "name": f"{FILAMENT} {i + 1}"}
        (work / f"filament{i + 1}.json").write_text(json.dumps(f))
        fl.append(str(work / f"filament{i + 1}.json"))
    args = [*cmd, "--load-settings", f"{work / 'machine.json'};{work / 'process.json'}", "--load-filaments", ";".join(fl),
            *(["--arrange", "1"] if per_plate > 1 else []), "--slice", "0", "--outputdir", str(work), str(work / "plate.3mf")]
    t0 = time.time()
    p = subprocess.run(args, capture_output=True, text=True, timeout=1800, errors="replace")
    gcodes = sorted(work.glob("*.gcode"))
    if not gcodes:
        tail = (p.stderr or p.stdout).strip().splitlines()[-3:]
        log.warning("colour slice failed (%s): %s", p.returncode, " | ".join(tail))
        raise ValueError("OrcaSlicer couldn't slice it" + (f": {tail[-1][:160]}" if tail else "."))
    dest_dir = Path(path).parent / "sliced"
    dest_dir.mkdir(exist_ok=True)
    dest = dest_dir / f"{Path(path).stem} - P1S {label}.gcode"
    shutil.move(str(gcodes[0]), dest)
    n = _gcode_numbers(dest)
    each = n.get("grams_each") or []
    res = {"gcode": str(dest), "printer": "Bambu Lab P1S (AMS)", "process": PROCESS, "colours": colours,
           "secs": round(time.time() - t0, 1), **n,
           "per_colour": [{"colour": c, "grams": g} for c, g in zip(colours, each)]}
    res["fits_per_plate"], res["per_plate"] = fits, per_plate
    try:
        cache.write_text(json.dumps({"key": key, "res": res}))
    except OSError:
        pass
    return _with_quantity(res, quantity, res["per_plate"])


def _with_quantity(res: dict, quantity: int, per_plate: int) -> dict:
    res = dict(res)
    if quantity > 1:
        per_plate = res.get("per_plate") or per_plate
        plates = -(-quantity // per_plate)
        res["quantity"], res["plates"] = quantity, plates
        res["total_hours"] = round(res.get("hours", 0) * plates, 1)
        res["total_grams"] = round(res.get("grams", 0) * plates, 1)
    return res


# --- files from WhatsApp ------------------------------------------------------------------------------------------
def save_upload(name: str, data: bytes, sender: str = "") -> Path:
    day = time.strftime("%Y-%m-%d")
    d = INBOX / day
    d.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w .()+-]", "_", Path(name).name)[:120] or "file.3mf"
    dest = d / stem
    i = 1
    while dest.exists():
        dest = d / f"{Path(stem).stem} ({i}){Path(stem).suffix}"
        i += 1
    dest.write_bytes(data)
    log.info("colorjob: kept %s from %s", dest.name, sender or "?")
    return dest


def recent(minutes: float = 1440) -> list[Path]:
    """Model files that came in over WhatsApp lately, newest first."""
    now = time.time()
    files = [f for f in INBOX.rglob("*") if f.is_file() and f.suffix.lower() in MODEL_KINDS and now - f.stat().st_mtime < minutes * 60]
    return sorted(files, key=lambda f: f.stat().st_mtime, reverse=True)
