"""3MF -> STL the way the format says, not "every mesh in the file, merged".

A 3MF is a build list: each build item is an object (a mesh, or components: other objects, each placed by its own
transform), placed by the item's transform. Slicer projects (Bambu Studio, Orca) add parts to an object that must
never print: a modifier, a support blocker, or a *negative part* (a logo cut out of the model). A generic loader
ignores which mesh is which: Jonathan's designer krippe has the sculpture (object 1, type "model") and a 30 mm logo to
subtract (object 2, type "other") in one mesh file, and trimesh put the whole file in twice, once upside down: the
sculpture doubled, a blob with wings, five hours of plastic.

  load(path)      [Item(name, mesh, skipped)]: one per printable build item, in the pose the project gives it (its scale
                  and rotation applied), dropped to z = 0
  convert(path)   the same written as STL files next to the 3MF ("<name> (converted).stl"); cached until the 3MF changes

Units are honoured (a 3MF in inches or metres comes out in mm); transforms are the 3MF's row-vector 3x4 form.
"""
import logging
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

log = logging.getLogger("batsy.threemf")
UNITS = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}
MAX_UNPACKED = 400 * 1024 * 1024  # one file inside, unpacked: a zip bomb stops here
NEVER = {"negative_part", "modifier_part", "support_blocker", "support_enforcer"}  # Bambu / Orca part kinds
MODEL_FILE = "3D/3dmodel.model"
SETTINGS = "Metadata/model_settings.config"


@dataclass
class Item:
    name: str
    mesh: object                      # trimesh.Trimesh, mm
    skipped: list = field(default_factory=list)  # parts left out, said as "logo (negative part)"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _attr(el, name: str, default=None):
    """An attribute by its local name (the production extension's p:path has a namespace)."""
    for k, v in el.attrib.items():
        if _local(k) == name:
            return v
    return default


def _matrix(text: str | None) -> np.ndarray:
    """3MF "m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32" (row vectors: p' = p @ R + t) as a 4x4 for column
    vectors."""
    v = [float(x) for x in (text or "").split()]
    m = np.eye(4)
    if len(v) == 12:
        m[:3, :3] = np.array(v[:9]).reshape(3, 3).T
        m[:3, 3] = v[9:]
    return m


def _read(z: zipfile.ZipFile, name: str):
    import xml.etree.ElementTree as ET

    if z.getinfo(name).file_size > MAX_UNPACKED:
        raise ValueError("That 3MF is too big to unpack safely.")
    return ET.fromstring(z.read(name))


def _objects(root) -> tuple[dict, float]:
    """{object id: {"type", "verts", "tris", "parts": [(path or None, id, 4x4)]}} and the file's unit in mm."""
    unit = UNITS.get((root.get("unit") or "millimeter").lower(), 1.0)
    out = {}
    for el in root.iter():
        if _local(el.tag) != "object":
            continue
        o = {"type": el.get("type", "model"), "verts": None, "tris": None, "parts": []}
        for ch in el:
            if _local(ch.tag) == "mesh":
                for part in ch:
                    kind = _local(part.tag)
                    keys = ("x", "y", "z") if kind == "vertices" else ("v1", "v2", "v3")
                    if kind in ("vertices", "triangles"):
                        rows = [tuple(c.attrib[k] for k in keys) for c in part]
                        o["verts" if kind == "vertices" else "tris"] = np.array(
                            rows, dtype=np.float64 if kind == "vertices" else np.int64).reshape(-1, 3)
            elif _local(ch.tag) == "components":
                o["parts"] = [(_attr(c, "path"), int(c.get("objectid")), _matrix(c.get("transform")))
                              for c in ch if _local(c.tag) == "component"]
        out[int(el.get("id"))] = o
    return out, unit


def _settings(z: zipfile.ZipFile) -> tuple[dict, dict]:
    """Bambu / Orca's own notes: {object id: name} and {(object id, part id): kind}."""
    names, kinds = {}, {}
    if SETTINGS not in z.namelist():
        return names, kinds
    try:
        root = _read(z, SETTINGS)
    except Exception as e:
        log.warning("3mf settings unreadable: %s", e)
        return names, kinds
    for ob in root.iter("object"):
        oid = int(ob.get("id", -1))
        for md in ob.findall("metadata"):
            if md.get("key") == "name":
                names[oid] = md.get("value")
        for p in ob.findall("part"):
            kinds[(oid, int(p.get("id", -1)))] = (p.get("subtype") or "normal_part", next(
                (m.get("value") for m in p.findall("metadata") if m.get("key") == "name"), ""))
    return names, kinds


def _flatten(files: dict, path: str, oid: int, m: np.ndarray, kinds: dict, skipped: list, depth: int = 0):
    """The meshes under one object as (vertices, triangles) already placed by every transform on the way down."""
    obj = files.get(path, {}).get(oid)
    if obj is None or depth > 8:
        return
    if obj["verts"] is not None and obj["tris"] is not None:
        if obj["type"] == "model":
            v = np.c_[obj["verts"], np.ones(len(obj["verts"]))] @ m.T
            tris = obj["tris"] if np.linalg.det(m[:3, :3]) >= 0 else obj["tris"][:, ::-1]  # a mirror flips the winding
            yield v[:, :3], tris
        else:
            skipped.append(f"object {oid} ({obj['type']})")
    for cpath, cid, cm in obj["parts"]:
        kind, name = kinds.get((oid, cid), ("normal_part", ""))
        if kind in NEVER:
            skipped.append(f"{name or 'part ' + str(cid)} ({kind.replace('_', ' ')})")
            continue
        yield from _flatten(files, (cpath or path).lstrip("/"), cid, m @ cm, kinds, skipped, depth + 1)


def load(path: Path) -> list[Item]:
    """The printable build items of a 3MF, as meshes in mm (what the project places, nothing else)."""
    import trimesh

    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise ValueError("That isn't a valid 3MF file.") from e
    with z:
        if MODEL_FILE not in z.namelist():
            raise ValueError("That 3MF has no model in it.")
        root = _read(z, MODEL_FILE)
        objs, unit = _objects(root)
        files = {MODEL_FILE: objs}
        for el in root.iter():  # other model files its components point to (Bambu keeps the meshes in 3D/Objects)
            p = _attr(el, "path")
            if p and p.lstrip("/") not in files and p.lstrip("/") in z.namelist():
                files[p.lstrip("/")] = _objects(_read(z, p.lstrip("/")))[0]
        names, kinds = _settings(z)
        items = [(int(i.get("objectid")), _matrix(i.get("transform"))) for i in root.iter()
                 if _local(i.tag) == "item" and i.get("printable", "1") != "0"]
        if not items:  # no build list: every model object, where it is
            items = [(i, np.eye(4)) for i, o in files[MODEL_FILE].items() if o["type"] == "model"]
        out = []
        for oid, m in items:
            skipped, verts, tris, base = [], [], [], 0
            for v, t in _flatten(files, MODEL_FILE, oid, m, kinds, skipped):
                verts.append(v * unit)
                tris.append(t + base)
                base += len(v)
            if not verts:
                continue
            mesh = trimesh.Trimesh(np.vstack(verts), np.vstack(tris), process=False)
            mesh.merge_vertices()
            mesh.remove_unreferenced_vertices()
            mesh.apply_translation([0, 0, -float(mesh.bounds[0][2])])  # on the bed
            out.append(Item(names.get(oid) or f"object {oid}", mesh, skipped))
    if not out:
        raise ValueError("That 3MF has nothing printable in it.")
    return out


def convert(path: Path) -> list[Path]:
    """STL files for a 3MF's printable items, next to it ("<name> (converted).stl"); re-made only if the 3MF (or this
    converter) is newer. Batsy-made, so the inbox doesn't announce or auto-slice them."""
    from batsy import inbox

    path = Path(path)
    newest = max(path.stat().st_mtime, Path(__file__).stat().st_mtime)

    def name(k: int) -> Path:
        return path.with_name(f"{path.stem} (converted){'' if k == 0 else f' {k + 1}'}.stl")

    cached = []
    for k in range(64):
        if name(k).exists() and name(k).stat().st_mtime >= newest:
            cached.append(name(k))
        else:
            break
    if cached:
        return cached
    outs = []
    for k, it in enumerate(load(path)):
        it.mesh.export(str(name(k)))
        inbox.made(name(k))
        outs.append(name(k))
        x, y, z = (round(float(v), 1) for v in it.mesh.extents)
        log.info("3mf: %s -> %s (%s, %d triangles, %.0f x %.0f x %.0f mm)%s", path.name, name(k).name, it.name,
                 len(it.mesh.faces), x, y, z, f"; left out: {', '.join(it.skipped)}" if it.skipped else "")
    return outs
