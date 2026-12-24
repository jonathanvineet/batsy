"""Slicing 3D models for your printer with OrcaSlicer, using the presets you sent Batsy.

Send Batsy a printer bundle from Creality Print or OrcaSlicer (.creality_printer / .orca_printer: a zip of
printer/, process/ and maybe filament/ JSON) and it becomes "your printer": import_bundle() keeps it in
~/.local/share/batsy/printer/. Then every 3D model you send (STL, 3MF, OBJ, STEP) is sliced in the background with
your default process ("nice"), and Batsy says how long the print takes and how much filament it needs. The G-code
goes next to the model, in a "sliced" folder, ready for the SD card.

Your presets only list what you changed: each "inherits" a system profile ("0.20mm Standard @Creality Ender-5 S1
0.4 nozzle"). OrcaSlicer's command line wants complete profiles, so flatten() follows the chain through Orca's own
Creality profiles (by name, or the closest name: Creality Print calls some of them slightly differently) and
merges your changes on top.

Voice: "slice it", "slice it with fast", "slice the iphone stand with litho", "how long will it take to print",
"which print profiles do I have".
"""
import json
import logging
import math
import re
import shlex
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.slicer")
PRINTER = DATA_DIR / "printer"           # printer.json, process/*.json, filament/*.json, settings.json
FLATPAK = "com.orcaslicer.OrcaSlicer"
MODELS = (".stl", ".3mf", ".obj", ".step", ".stp")
DEFAULT_PROCESS = "nicee"
_lock = threading.Lock()


# --- finding OrcaSlicer -------------------------------------------------------------------------------------
def _flatpak_root() -> Path | None:
    for base in (Path.home() / ".local/share/flatpak", Path("/var/lib/flatpak")):
        p = base / "app" / FLATPAK / "current" / "active" / "files"
        if p.exists():
            return p
    return None


ORCA_DATA = DATA_DIR / "orca-data"  # OrcaSlicer's settings folder for Batsy (its "system" folder must exist)


def command() -> list[str] | None:
    if _flatpak_root():
        (ORCA_DATA / "system").mkdir(parents=True, exist_ok=True)
        (ORCA_DATA / "user").mkdir(exist_ok=True)
        return ["flatpak", "run", FLATPAK, "--datadir", str(ORCA_DATA)]
    exe = shutil.which("orca-slicer") or shutil.which("OrcaSlicer")
    return [exe] if exe else None


ORCA_PROFILES = DATA_DIR / "orca-profiles"  # Orca's profile JSON from its GitHub (newer builds ship them packed, .opc)


def resources() -> Path | None:
    """Where OrcaSlicer's profiles are readable as JSON: the app's own (older builds), else the copy Batsy keeps."""
    root = _flatpak_root()
    for p in ([root / "share/OrcaSlicer/resources", root / "share/OrcaSlicer", root / "resources"] if root else []) + [ORCA_PROFILES]:
        if any((p / "profiles").glob("*/machine/*.json")):
            return p
    exe = shutil.which("orca-slicer")
    if exe:
        p = Path(exe).resolve().parent.parent / "resources"
        if (p / "profiles").exists():
            return p
    return None


# --- your presets ---------------------------------------------------------------------------------------------
def _pick_default(names: list[str], prefer: tuple) -> str:
    for want in prefer:
        hit = next((n for n in names if want in n.lower()), None)
        if hit:
            return hit
    return names[0] if names else ""


def import_bundle(path: Path) -> dict:
    """A .creality_printer / .orca_printer bundle (printer + processes + filaments) replaces your printer; a plain
    zip of process / filament JSON (e.g. "Process presets.zip") is added to it. Returns what's in it."""
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist() if n.endswith(".json") and not n.endswith("bundle_structure.json")}
    has_printer = any(n.split("/")[0] == "printer" for n in files)
    if has_printer and PRINTER.exists():
        shutil.rmtree(PRINTER)
    (PRINTER / "process").mkdir(parents=True, exist_ok=True)
    (PRINTER / "filament").mkdir(exist_ok=True)
    got = {"printer": None, "process": [], "filament": []}
    for name, data in files.items():
        try:
            cfg = json.loads(data)
        except ValueError:
            continue
        top = name.split("/")[0] if "/" in name else ""
        if not top:  # a loose JSON: what it is, from its keys
            top = "filament" if "filament_type" in cfg or "nozzle_temperature" in cfg else \
                "printer" if "printable_area" in cfg else "process"
        if top in ("printer", "machine"):
            (PRINTER / "printer.json").write_bytes(data)
            got["printer"] = cfg.get("name") or Path(name).stem
        elif top in ("process", "filament"):
            label = (cfg.get("name") or Path(name).stem).strip()
            (PRINTER / top / f"{_safe(label)}.json").write_bytes(data)
            got[top].append(label)
    if not (PRINTER / "printer.json").exists():
        raise ValueError("no printer profile yet: send the printer bundle first")
    old = settings() if not has_printer else {}
    procs, fils = processes(), filaments()
    st = {"bundle": path.name if has_printer else old.get("bundle", path.name), "imported": time.time(),
          "default": old.get("default") if old.get("default") in procs else _pick_default(procs, ("nicee", "nice", "standard")),
          "filament": old.get("filament") if old.get("filament") in fils else _pick_default(fils, ("main", "pla"))}
    (PRINTER / "settings.json").write_text(json.dumps(st))
    log.info("printer presets: %s (defaults %s / %s)", got, st["default"], st["filament"])
    return got


def filaments() -> list[str]:
    return sorted(p.stem for p in (PRINTER / "filament").glob("*.json")) if PRINTER.exists() else []


def _safe(s: str) -> str:
    return re.sub(r"[^\w .@-]", "_", s).strip() or "profile"


def settings() -> dict:
    try:
        return json.loads((PRINTER / "settings.json").read_text())
    except (OSError, ValueError):
        return {}


def _name_re(name: str) -> str:
    """A preset's name as a pattern that also matches how it's said or typed: "fast-belts" = "fast belts" = "fastbelts" (the request is normalised with hyphens removed)
    (the hyphen was missed when spoken, so "slice it with fast belts" quietly used the default preset, 2026-12-13)."""
    return r"[-_ ]*".join(re.escape(w) for w in re.split(r"[-_ ]+", name.lower()) if w)


def processes() -> list[str]:
    return sorted(p.stem for p in (PRINTER / "process").glob("*.json")) if PRINTER.exists() else []


def ready() -> bool:
    return (PRINTER / "printer.json").exists() and command() is not None


# --- complete profiles from the inheritance chain ------------------------------------------------------------
_index: dict[str, dict[str, Path]] = {}


def _system(kind: str) -> dict[str, Path]:
    """Orca's own profiles of a kind (machine / process / filament), by name."""
    if kind not in _index:
        found: dict[str, Path] = {}
        res = resources()
        if res:
            for f in (res / "profiles").glob(f"*/{kind}/*.json"):
                try:
                    name = json.loads(f.read_text()).get("name")
                except (OSError, ValueError):
                    continue
                if name:
                    found.setdefault(name, f)
        _index[kind] = found
    return _index[kind]


def _find(kind: str, name: str) -> Path | None:
    profiles = _system(kind)
    if name in profiles:
        return profiles[name]
    from rapidfuzz import fuzz, process  # Creality Print's name for it is often a little different

    key = lambda s: re.sub(r"[^a-z0-9.@]", "", s.lower().replace("ender-5", "ender5").replace(" nozzle", ""))  # noqa: E731
    best = process.extractOne(key(name), {n: key(n) for n in profiles}, scorer=fuzz.ratio)
    if best and best[1] >= 80:
        log.info("slicer: %r -> Orca's %r", name, best[2])
        return profiles[best[2]]
    return None


def flatten(cfg: dict, kind: str, depth: int = 0) -> dict:
    """cfg with everything it inherits filled in (parents first, cfg's own values on top)."""
    parent = cfg.get("inherits")
    base: dict = {}
    if parent and depth < 12:
        f = _find(kind, parent)
        if f:
            base = flatten(json.loads(f.read_text()), kind, depth + 1)
        else:  # Orca's own profiles are packed (.opc) in newer versions: let OrcaSlicer resolve the base itself
            return {**cfg, "from": "User"}
    out = {**base, **cfg}
    out.pop("inherits", None)
    out["from"] = "User"
    return out


def _filament(printer: dict) -> dict:
    chosen = settings().get("filament")
    if chosen and (PRINTER / "filament" / f"{chosen}.json").exists():
        return flatten(json.loads((PRINTER / "filament" / f"{chosen}.json").read_text()), "filament")
    for name in (printer.get("default_filament_profile") or []) + ["Creality Generic PLA", "Generic PLA"]:
        f = _find("filament", name)
        if f:
            return flatten(json.loads(f.read_text()), "filament")
    return {}


# --- tweaks: "make it strong", "fast but good quality" -> changes to the preset --------------------------------
def _num(v, default=0.0) -> float:
    try:
        return float(str(v[0] if isinstance(v, list) else v).rstrip("%"))
    except (ValueError, TypeError, IndexError):
        return default


def _f(x: float) -> str:
    """40.0 -> "40", 0.12 -> "0.12": how OrcaSlicer writes numbers."""
    return str(int(x)) if float(x).is_integer() else str(round(x, 3))


# "no X", "without X", "don't use X", "remove the X", "turn off X": that setting off
NEG = r"(?:no|without|don'?t (?:use|want|add|do)|do not (?:use|want|add)|remove|turn off|disable|skip|stop using|get rid of)" \
      r"\s+(?:the\s+|any\s+|a\s+)?"
# "don't use fuzzy skin, keep the other changes and slice it again": a change to the LAST slice, then slice
AGAIN = re.compile(r"^(?P<wish>(?:don'?t|do not|no|without|remove|turn off|disable|use|add|keep|change|reduce|increase|"
                   r"lower|raise|set|put|make|switch|go|try|only)\b.*?)[ ,]+(?:and |but |so )?(?:then )?(?:re ?slice|slice)"
                   r"(?: (?:it|that|this|the model|the print|[\w-]+))?(?: again)?$")
FILLERS = re.compile(r"\b(?:uh+|um+|er+|(?<![0-9] )(?<![0-9])mm+|hmm+|like|you know|i mean)\b")
# infill patterns you might name -> OrcaSlicer's value
PATTERNS = {"gyroid": "gyroid", "grid": "grid", "honeycomb": "honeycomb", "3d honeycomb": "3dhoneycomb",
            "lightning": "lightning", "cubic": "cubic", "adaptive cubic": "adaptivecubic", "triangles": "triangles",
            "triangle": "triangles", "lines": "line", "line": "line", "zig zag": "zig-zag", "zigzag": "zig-zag",
            "rectilinear": "zig-zag", "concentric": "concentric", "cross hatch": "crosshatch", "crosshatch": "crosshatch"}
# What a plain settings instruction is made of ("slice it with 0.16 layer height and 20% infill"). Anything left
# over ("…because it takes too long", "…but stronger", "five of them") needs judgement: the print expert.
_PLAIN = re.compile(r"\b(?:with|and|at|a|an|the|of|to|use|using|set|put|add|on|off|no|without|plus|also|please|then|"
                    r"mm|millimet\w*|percent|layers?|layer height|height|infill|fill|density|pattern|walls?|"
                    r"perimeters?|wall loops?|supports?|tree|brim|ironing|iron|fuzzy|skin|"
                    + "|".join(sorted(PATTERNS, key=len, reverse=True)) + r")\b|\d+(?:\.\d+)?\s*%?|%")


def canonical(n: str) -> tuple[str, bool]:
    """(the request as "slice it ...", is it a change to the last slice?). "don't use fuzzy skin and slice it again"
    -> ("slice it again don't use fuzzy skin", True)."""
    n = re.sub(r"\s+", " ", FILLERS.sub(" ", n.lower())).strip()
    n = re.sub(r"^[a-z]{1,2} (?=(?:please )?(?:re ?slice|slice|print)\b)", "", n)
    n = re.sub(r"\b(?:fudgy|fussy|fuzzie|fozzy|foggy)\b", "fuzzy", n)  # how the mic hears "fuzzy"
    n = re.sub(r"\b(0?\.\d{1,2})\s*(?:light|lite|late|lair|leyer|liar)\b", r"\1 layer", n)  # ...and "0.16 layer"
    m = AGAIN.match(n)
    if m:
        return "slice it again " + m.group("wish"), True
    return n, bool(re.match(r"(?:please )?(?:re ?slice|slice) (?:it|that|this|the model|[\w-]+) again\b", n))


# "scale it down to 50 mm and slice it", "i'll resize the mask to 8 cm tall", "make it 80 percent": plain arithmetic
RESIZE = re.compile(r"^(?:[a-z]{1,2} |i'?ll |i will |can you |could you |please |now |just )*(?:scale|resize|shrink|"
                    r"enlarge|make)\s+(?P<what>it|this|that|the model|the last one|.+?)?\s*(?:down |up )?"
                    r"(?:to|by|at)?\s*(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>mm|millimet\w*|cm|centimet\w*|percent|%)"
                    r"(?:\s+(?P<axis>tall|high|height|wide|width|long|length|across|big|size))?(?P<rest>.*)$")


def cut(model: Path, mm: float, keep: str = "top") -> tuple[Path, str]:
    """Cut a model flat at a height and keep one part ("cut the bottom 20 cm off and keep the top": mm = 200, keep = top;
    keep = bottom keeps the first `mm` from the bed). Saved next to the model as "<name> top 35 mm.stl", closed, its cut face
    flat on the bed (z = 0). Returns (the new file, what was done, in words)."""
    import numpy as np
    import trimesh

    if model.suffix.lower() == ".3mf":
        model = usable([model])[0]
    m = trimesh.load(str(model), force="mesh")
    lo, hi = m.bounds
    height = float(hi[2] - lo[2])
    if not 0 < mm < height:
        raise ValueError(f"It is {height:.0f} mm tall; a cut at {mm:g} mm doesn't split it.")
    at = float(lo[2]) + mm
    keep = "bottom" if str(keep).lower().startswith(("b", "low")) else "top"
    z0, z1 = (at, float(hi[2]) + 5) if keep == "top" else (float(lo[2]) - 5, at)
    box = trimesh.creation.box(bounds=[[lo[0] - 5, lo[1] - 5, z0], [hi[0] + 5, hi[1] + 5, z1]])
    part = None
    for eng in ("manifold", None):  # (manifold3d keeps it closed; the default engine is the fallback)
        try:
            part = trimesh.boolean.intersection([m, box], engine=eng) if eng else trimesh.boolean.intersection([m, box])
            break
        except Exception as e:
            log.info("cut: engine %s failed: %s", eng, e)
    if part is None or not len(part.faces):
        raise ValueError("The cut came out empty.")
    part.apply_translation([0, 0, -float(part.bounds[0][2])])
    kept = float(part.extents[2])
    out = model.with_name(f"{model.stem} - {keep} {kept if keep == 'top' else mm:.0f} mm.stl")
    from batsy import inbox

    inbox.made(out)  # ours, not something you sent
    part.export(str(out))
    x, y, z = (round(float(v), 1) for v in part.extents)
    try:
        base = float(part.section(plane_origin=[0, 0, 0.02], plane_normal=[0, 0, 1]).to_2D()[0].area)
    except Exception:
        base = 0.0
    note = (f"Cut {model.stem.replace('_', ' ')} at {mm:g} mm and kept the {keep}: {x:g} by {y:g} by {z:g} mm, "
            f"{'closed' if part.is_watertight else 'NOT fully closed (check it)'}" + (f", lying on {base:.0f} square millimetres of flat cut face" if base else ""))
    if base and base < 400 and z > 20:
        note += ". Small base for its height: it may need a wide brim and supports"
    log.info("cut %s at %.1f keep %s -> %s", model.name, mm, keep, out.name)
    return out, note


def split(model: Path) -> tuple[list[Path], str]:
    """A model made of several separate pieces, as one file each ("<name> part 1.stl" ...), each lying on its own base at z = 0.
    Returns (the files, what was found in words). One piece only: (the model itself, a note saying so). Tiny specks (stray
    shells under 1% of the biggest piece's volume) are left out."""
    import trimesh

    if model.suffix.lower() == ".3mf":
        model = usable([model])[0]
    m = trimesh.load(str(model), force="mesh")
    pieces = [p for p in m.split(only_watertight=False) if len(p.faces) >= 4]
    if len(pieces) > 1:
        big = max(abs(float(p.volume)) for p in pieces)
        pieces = [p for p in pieces if abs(float(p.volume)) >= big * 0.01]
    if len(pieces) < 2:
        return [model], f"{model.stem.replace('_', ' ')} is one piece, nothing to split"
    from batsy import inbox

    pieces.sort(key=lambda p: -float(p.extents[0] * p.extents[1]))
    out, sizes = [], []
    for i, p in enumerate(pieces, 1):
        p = p.copy()
        p.apply_translation(-p.bounds[0])
        f = model.with_name(f"{model.stem} part {i}.stl")
        inbox.made(f)
        p.export(str(f))
        out.append(f)
        sizes.append("{:g} by {:g} by {:g}".format(*(round(float(v), 1) for v in p.extents)))
    log.info("split %s into %d pieces", model.name, len(out))
    return out, f"{model.stem.replace('_', ' ')} is {len(out)} separate pieces ({'; '.join(sizes)} mm)"


def resize(model: Path, num: float, unit: str, axis: str | None) -> tuple[Path, str]:
    """A scaled copy next to the model ("mask small 50mm.stl"): its biggest side (or its height/width) becomes the
    size you said, or N percent. Returns (the copy, what was done to say)."""
    import trimesh

    if model.suffix.lower() == ".3mf":  # (resized as the STL of what it prints, not every mesh in the project)
        model = usable([model])[0]
    m = trimesh.load(str(model), force="mesh")
    ext = [float(v) for v in m.extents]
    if unit.startswith(("percent", "%")):
        f, tag = num / 100, f"{num:g}pct"
    else:
        mm = num * (10 if unit.startswith("c") else 1)
        i = 2 if axis in ("tall", "high", "height") else 0 if axis in ("wide", "width") else \
            1 if axis in ("long", "length") else ext.index(max(ext))
        f, tag = mm / ext[i], f"{mm:g}mm"
    if not 0.01 < f < 100:
        raise ValueError(f"That would make it {f:g} times its size; say it again?")
    m.apply_scale(f)
    out = model.with_name(f"{model.stem} {tag}{'.stl' if model.suffix.lower() == '.obj' else model.suffix}")
    from batsy import inbox

    inbox.made(out)  # ours, not something you sent
    m.export(str(out))
    x, y, z = (round(float(v), 1) for v in m.extents)
    log.info("resized %s x%.3f -> %s (%s x %s x %s mm)", model.name, f, out.name, x, y, z)
    return out, f"Scaled {model.stem.replace('_', ' ')} to {x:g} by {y:g} by {z:g} millimetres"


def explicit(n: str) -> bool:
    """Is this a plain "slice it with <settings>" (or "with <preset>") that needs no thinking? Then Batsy does it
    itself, in seconds, without asking Claude."""
    if RESIZE.match(canonical(n)[0]):
        return True
    t, _ = canonical(n)
    if LAY.search(t):  # "slice the mask lying down", "lay it flat and slice it with 0.16 layer height"
        t = re.sub(r"^(?:and|then|,)\s+(?:then\s+)?", "", re.sub(r"\s+", " ", LAY.sub(" ", t)).strip(" ,"))
        t = re.sub(r"\s+(?:in|with|on)(?: the| its)?$", "", t)
        if re.match(r"(?:please )?(?:re ?slice|slice|print) (?:the |my )?[\w-]+(?: [\w-]+)?$", t) or not t:
            return True
        if not re.match(r"(?:please )?(?:re ?slice|slice|print)\b", t):
            t = "slice it " + t
    t = re.sub(r"\b(?:again|keep|all|other|the|changes?|settings?|rest|same|but|do|don'?t|not|use|reduce|increase|"
               r"lower|raise|change|remove|turn|disable|get|rid|stop|using|want|everything|else)\b", " ", t)
    m = re.match(r"\s*(?:[a-z]{1,2}\s+)?(?:please\s+)?(?:re ?slice|slice|print)\s+(?:it|this|that|the model|the last one|again)\b(?P<w>.*)$", t)
    if not m:
        return False
    w = m.group("w")
    for name in sorted(processes(), key=len, reverse=True):  # "with fast": one of your presets
        w = re.sub(rf"\b{re.escape(name.lower())}\b(?: preset| profile| settings)?", " ", w)
    return not _PLAIN.sub(" ", w).strip(" ,.")


def plan(text: str, base: dict) -> tuple[dict, list[str]]:
    """What you asked for -> (overrides on top of the base process, what changed in words)."""
    t = FILLERS.sub(" ", text.lower())  # "with 0.16 uh layer height": speech fillers mustn't hide the setting
    t = re.sub(r"\b(0?\.\d{1,2})\s*(?:mm\s*)?(?:light|lite|late|lair|leyer|liar|lay)\b", r"\1 layer", t)  # misheard
    t = re.sub(r"\b(?:fudgy|fussy|fuzzie|fozzy|fuzz|foggy)\b", "fuzzy", t)
    o: dict = {}
    mz = re.search(r"\b(?:support )?top z(?: distance| gap)? (?:of |to |is |at )?(\d*\.?\d+)", t)
    if mz:
        o["support_top_z_distance"] = mz.group(1)
    mx = re.search(r"\b(?:support )?(?:x ?y|xy|horizontal)(?: distance| gap)? (?:of |to |is |at )?(\d*\.?\d+)", t)
    if mx:
        o["support_object_xy_distance"] = mx.group(1)
    if mz or mx:  # the numbers belong to the support, not to the layer height
        t = re.sub(r"\b(?:support )?(?:top z|x ?y|xy|horizontal)(?: distance| gap)? (?:of |to |is |at )?\d*\.?\d+", " ", t)
    has = lambda *ws: any(re.search(rf"\b{w}\b", t) for w in ws)  # noqa: E731
    fast, quality = has("fast", "faster", "quick", "quickly", "speed", "draft", "rush"), \
        has("quality", "fine", "finer", "detail", "detailed", "smooth", "smoother", "nice", "pretty", "clean")
    strong = has("strong", "stronger", "sturdy", "durable", "tough", "solid", "rigid", "functional", "load", "drops?")
    light = has("light", "lighter", "less filament", "cheap", "cheaper", "save filament", "hollow")
    walls, infill = _num(base.get("wall_loops"), 2), _num(base.get("sparse_infill_density"), 15)
    layer = _num(base.get("layer_height"), 0.2)
    if strong:
        o["wall_loops"] = str(max(4, int(walls) + 2))
        o["top_shell_layers"] = str(max(5, int(_num(base.get("top_shell_layers"), 4)) + 1))
        o["bottom_shell_layers"] = str(max(4, int(_num(base.get("bottom_shell_layers"), 3)) + 1))
        o["sparse_infill_density"] = f"{int(max(40, infill))}%"
        o["sparse_infill_pattern"] = "gyroid"
    if light and not strong:
        o["wall_loops"] = "2"
        o["sparse_infill_density"] = "10%"
        o["sparse_infill_pattern"] = "lightning"
        o["top_shell_layers"], o["bottom_shell_layers"] = "3", "3"
    if fast and quality:  # quick, but the outside still looks good
        o["layer_height"] = "0.2"
        o["outer_wall_speed"] = _f(min(60, max(40, _num(base.get("outer_wall_speed"), 40))))
        o["inner_wall_speed"] = _f(max(120, _num(base.get("inner_wall_speed"), 80)))
        o["sparse_infill_speed"] = _f(max(180, _num(base.get("sparse_infill_speed"), 120)))
        o["internal_solid_infill_speed"] = _f(max(150, _num(base.get("internal_solid_infill_speed"), 100)))
        if not strong:
            o["sparse_infill_pattern"] = "gyroid"
            o.setdefault("sparse_infill_density", f"{int(min(infill, 15))}%")
    elif fast:
        o["layer_height"] = "0.28" if has("draft", "very fast", "fastest", "rush") else "0.24"
        o["outer_wall_speed"] = _f(max(80, _num(base.get("outer_wall_speed"), 60)))
        o["inner_wall_speed"] = _f(max(150, _num(base.get("inner_wall_speed"), 80)))
        o["sparse_infill_speed"] = _f(max(200, _num(base.get("sparse_infill_speed"), 120)))
        if not strong:
            o["sparse_infill_pattern"] = "lightning"
            o.setdefault("sparse_infill_density", f"{int(min(infill, 12))}%")
        o["ironing_type"] = "no ironing"
    elif quality:
        o["layer_height"] = _f(0.1 if has("finer", "very fine", "finest") else min(0.12, layer) if layer > 0.12 or
                               has("fine", "detail", "detailed", "smooth", "smoother") else min(layer, 0.16))
        o["outer_wall_speed"] = _f(min(25, _num(base.get("outer_wall_speed"), 40)))
        o["ironing_type"] = "top"
        o["seam_position"] = "back"
    # exact values: "40% infill", "5 walls", "0.12 layers", "no supports", "add a brim"
    m = re.search(r"(\d{1,3})\s*(?:%|percent)?\s*(?:infill|fill)\b|infill (?:of |to |at )?(\d{1,3})\s*(?:%|percent)?", t)
    if m:
        o["sparse_infill_density"] = f"{min(100, int(m.group(1) or m.group(2)))}%"
    m = re.search(r"(\d{1,2})\s*(?:walls?|perimeters?)|(?:walls?|perimeters?) (?:of |to )?(\d{1,2})", t)
    if m:
        o["wall_loops"] = str(min(12, int(m.group(1) or m.group(2))))
    m = re.search(r"(0?\.\d{1,2})\s*(?:mm)?\s*(?:layers?|layer height)|layer height (?:of |to )?(0?\.\d{1,2})", t) or \
        (None if "nozzle" in t else re.search(r"(?<![\d.])(0?\.(?:0[6-9]|[1-3]\d?))(?![\d%])()", t))  # bare "0.16"
    if m:
        o["layer_height"] = str(max(0.06, min(0.32, float(m.group(1) or m.group(2)))))
    if has(f"{NEG}supports?", "supports? off"):
        o["enable_support"] = "0"
    elif has("supports?", "with supports?", "add supports?") and "support_on_build_plate_only" not in o:
        o["enable_support"], o["support_type"] = "1", "tree(auto)"
    if has("(?:supports?|support) (?:only )?(?:on|from|in) (?:the )?(?:bed|build ?plate|plate)(?: only)?", "(?:bed|build ?plate|plate) only supports?",
           "supports? (?:in|on) bed only", "supports? only (?:on|in|from) (?:the )?(?:bed|build ?plate|plate)"):
        o["enable_support"], o["support_on_build_plate_only"] = "1", "1"  # from the bed up: never on the model's surface
        o.setdefault("support_type", "normal(auto)")
    if has(f"{NEG}brim", "brim off"):
        o["brim_type"] = "no_brim"
    elif has("brim"):
        o["brim_type"], o["brim_width"] = "outer_only", "8"
    if has(f"{NEG}iron(?:ing)?", "ironing off"):
        o["ironing_type"] = "no ironing"
    elif has("ironing", "iron"):
        o["ironing_type"] = "top"
    if has(f"{NEG}fuzzy(?: skin)?", "fuzzy(?: skin)? off"):
        o["fuzzy_skin"] = "none"
    elif has("fuzzy(?: skin)?"):
        o["fuzzy_skin"] = "external"  # the outside only: a textured look, the holes stay true
    m = re.search(rf"\b({'|'.join(PATTERNS)})\b", t)
    if m:
        o["sparse_infill_pattern"] = PATTERNS[m.group(1)]
    names = {"layer_height": "layers", "wall_loops": "walls", "sparse_infill_density": "infill",
             "sparse_infill_pattern": "infill pattern", "top_shell_layers": "top layers", "bottom_shell_layers": "bottom layers",
             "outer_wall_speed": "outer wall speed", "inner_wall_speed": "inner wall speed",
             "sparse_infill_speed": "infill speed", "enable_support": "supports", "brim_type": "brim", "ironing_type": "ironing",
             "fuzzy_skin": "fuzzy skin", "support_on_build_plate_only": "supports on the bed only",
             "support_top_z_distance": "support top z distance", "support_object_xy_distance": "support xy distance"}
    notes = []
    for k, v in o.items():
        was_v = base.get(k, "")
        was_v = was_v[0] if isinstance(was_v, list) and was_v else was_v
        same = str(was_v) == v or (_num(was_v, -1) == _num(v, -2) and str(v).rstrip("%").replace(".", "").isdigit())
        if k in names and not same:
            was = base.get(k, "?")
            was = was[0] if isinstance(was, list) and was else was
            pretty = {"1": "on", "0": "off", "no_brim": "off", "outer_only": "on", "top": "on", "no ironing": "off",
                      "external": "on", "none": "off"}.get(v, v)
            notes.append(f"{names[k]} {pretty}" + (f" (was {was})" if was not in ("?", "") else ""))
    return o, notes


SAFE_KEYS = {"support_on_build_plate_only", "layer_height", "wall_loops", "sparse_infill_density", "sparse_infill_pattern", "top_shell_layers",
             "bottom_shell_layers", "outer_wall_speed", "inner_wall_speed", "sparse_infill_speed",
             "internal_solid_infill_speed", "enable_support", "support_type", "brim_type", "brim_width", "ironing_type",
             "seam_position", "infill_wall_overlap", "wall_generator", "top_surface_pattern", "only_one_wall_top",
             "support_top_z_distance", "support_threshold_angle", "support_object_xy_distance", "elefant_foot_compensation",
             "xy_hole_compensation", "xy_contour_compensation", "fuzzy_skin", "top_surface_speed", "initial_layer_speed",
             "travel_speed", "line_width", "outer_wall_acceleration"}
KNOWLEDGE = Path(__file__).with_name("printer_knowledge.md")  # the printer, your presets, problem -> setting


def plan_with_claude(text: str, base: dict, cfg=None) -> tuple[dict, list[str]]:
    """Wishes the rules don't cover ("it has to survive drops", "it's a hook for a heavy bag") -> overrides, only
    from SAFE_KEYS and within sane limits."""
    from batsy import claude_code

    current = {k: base.get(k) for k in sorted(SAFE_KEYS) if k in base}
    notes = KNOWLEDGE.read_text() if KNOWLEDGE.exists() else ""
    prompt = (f"{notes}\n\nA 3D print on the Ender-5 Pro above (0.4 mm nozzle, PLA), sliced in OrcaSlicer. "
              f"The user says: \"{text}\".\n"
              f"Current process settings: {json.dumps(current)}\n"
              f"Answer ONLY with a JSON object of the OrcaSlicer settings to change (keys only from: {sorted(SAFE_KEYS)}), "
              "string values like OrcaSlicer uses (\"40%\", \"5\", \"0.16\", \"gyroid\"), then a key \"why\" with one short "
              "sentence. Keep it printable: layer 0.08-0.28, walls 1-10, speeds 20-250.")
    out = claude_code.run(prompt, "tuning print settings", args=["--model", "sonnet"], timeout=120, cfg=cfg)
    m = re.search(r"\{.*\}", out, re.S)
    if not m:
        return {}, []
    try:
        got = json.loads(m.group(0))
    except ValueError:
        return {}, []
    why = str(got.pop("why", "")).strip()
    o = {k: str(v) for k, v in got.items() if k in SAFE_KEYS}
    if "layer_height" in o:
        o["layer_height"] = str(max(0.06, min(0.32, _num(o["layer_height"], 0.2))))
    if "wall_loops" in o:
        o["wall_loops"] = str(max(1, min(10, int(_num(o["wall_loops"], 3)))))
    return o, ([why] if why else []) + [f"{k.replace('_', ' ')} {v}" for k, v in o.items()]


def save_process(name: str, base_name: str, overrides: dict) -> str:
    """Keep a tweak as a preset of your own ("save it as strong")."""
    base = json.loads((PRINTER / "process" / f"{base_name}.json").read_text())
    new = {**base, **overrides, "name": name, "print_settings_id": name}
    (PRINTER / "process" / f"{_safe(name)}.json").write_text(json.dumps(new, indent=1))
    return name


# --- slicing ---------------------------------------------------------------------------------------------------
def _process_file(name: str | None) -> tuple[str, Path]:
    names = processes()
    if not names:
        raise ValueError("I don't have any print profiles. Send me your printer bundle first.")
    # "nicee (custom)": the result of a slice says how it was tuned; the preset is still "nicee"
    want = re.sub(r"\s*\([^)]*\)\s*$", "", (name or settings().get("default") or DEFAULT_PROCESS)).lower()
    k = lambda x: re.sub(r"[-_ ]+", "", x.lower())  # noqa: E731  ("fast belts" = "fast-belts" = "fastbelts")
    pick = next((n for n in names if n.lower() == want), None) or next((n for n in names if k(n) == k(want)), None) \
        or next((n for n in names if want in n.lower()), None)
    if not pick:
        raise ValueError(f"I don't have a profile called {name}. I have {', '.join(names)}.")
    return pick, PRINTER / "process" / f"{pick}.json"


def _walk(lines: list[str]):
    """Each line with the nozzle's state before it: (line, x, y, z, layer, retracted mm). Extrusion is relative:
    a negative E retracts (a plain "G1 E-3.5" or a wipe move), a plain positive "G1 E5" un-retracts."""
    x = y = z = 0.0
    layer, r = None, 0.0
    for ln in lines:
        yield ln, x, y, z, layer, r
        if ln.startswith(";Z:"):
            layer = ln[3:].strip()
        elif ln.startswith(("G1 ", "G0 ")):
            v = dict(re.findall(r"([XYZEF])(-?[\d.]+)", ln.split(";")[0]))
            x, y, z = float(v.get("X", x)), float(v.get("Y", y)), float(v.get("Z", z))
            if "E" in v:
                e = float(v["E"])
                if e < 0:
                    r -= e
                elif "X" not in v and "Y" not in v:
                    r = max(0.0, r - e)


def _iron_blocks(lines: list[str]) -> list[dict]:
    """The ironing passes: where each starts and ends in the file, and the nozzle's state at its start and end."""
    out, cur = [], None
    for k, (ln, x, y, z, layer, r) in enumerate(_walk(lines)):
        if cur and ln.startswith((";TYPE:", ";LAYER_CHANGE")):
            cur.update(end=k, ex=x, ey=y, ez=z, er=r)
            out.append(cur)
            cur = None
        if ln.startswith(";TYPE:Ironing"):
            cur = {"start": k, "layer": layer, "x": x, "y": y, "z": z, "r": r}
    return out


def _iron_area(lines: list[str], blk: dict) -> tuple[float, float]:
    """(ironed mm², the share of its bounding box it fills): a ring round an edge fills almost none of its box."""
    seg, px, py, xs, ys = 0.0, blk["x"], blk["y"], [], []
    for ln in lines[blk["start"]:blk["end"]]:
        v = dict(re.findall(r"([XYE])(-?[\d.]+)", ln.split(";")[0])) if ln.startswith("G1") else {}
        if "X" in v or "Y" in v:
            nx, ny = float(v.get("X", px)), float(v.get("Y", py))
            if float(v.get("E", 0)) > 0:
                seg += math.hypot(nx - px, ny - py)
                xs += [px, nx]
                ys += [py, ny]
            px, py = nx, ny
    area = seg * 0.1  # (ironing lines are 0.1 mm apart)
    box = (max(xs) - min(xs)) * (max(ys) - min(ys)) if xs else 0.0
    return area, (area / box if box else 0.0)


def _worth_ironing(lines: list[str], blk: dict) -> bool:
    area, fill = _iron_area(lines, blk)
    return area >= 20 and fill >= 0.2  # a real flat area, not a sliver or a ring round an edge


def _hop(frm: tuple, to: tuple, hop: float = 0.4) -> list[str]:
    """From nozzle state frm to state to ((x, y, z, retracted mm)): retracted and lifted for the hop."""
    out, r = [], frm[3]
    if r < 0.8:
        out.append(f"G1 E-{0.8 - r:.3f} F2400")
        r = 0.8
    out += [f"G1 Z{max(frm[2], to[2]) + hop:.3f} F8400", f"G1 X{to[0]:.3f} Y{to[1]:.3f} F9000", f"G1 Z{to[2]:.3f}"]
    if r > to[3]:
        out.append(f"G1 E{r - to[3]:.3f} F2400")
    elif r < to[3]:
        out.append(f"G1 E-{to[3] - r:.3f} F2400")
    return out


def cross_iron(a: Path, b: Path) -> int:
    """G-code a, ironed properly: its passes on slivers and rings dropped, and after each layer's last real pass, b's
    passes there (the same plate sliced with the iron along the top lines: the light finishing pass). Every hop is
    lifted and retracted, and the nozzle is put back exactly as a left it (place, height, retraction), so the rest
    of a runs as sliced. Returns how many finishing passes were added (0 when the two don't match layer for layer;
    a is still cleaned of slivers then)."""
    la, lb = a.read_text(errors="replace").splitlines(), b.read_text(errors="replace").splitlines()
    if not any(ln.startswith("; use_relative_e_distances = 1") for ln in la[-4000:]):
        return 0
    ba = _iron_blocks(la)
    bb = [x for x in _iron_blocks(lb) if _worth_ironing(lb, x)]
    keep = [x for x in ba if _worth_ironing(la, x)]
    drop = {x["start"]: x for x in ba if x not in keep}
    match = {x["layer"] for x in ba} == {x["layer"] for x in _iron_blocks(lb)}
    last = {}
    for blk in keep:
        last[blk["layer"]] = blk
    insert = {blk["end"]: blk for blk in last.values()} if match else {}
    out, added, secs, k = [], 0, 0.0, 0
    while k < len(la):
        if k in drop:  # a sliver: skipped, the nozzle taken straight to where its pass would have left it
            blk = drop[k]
            out += _hop((blk["x"], blk["y"], blk["z"], blk["r"]), (blk["ex"], blk["ey"], blk["ez"], blk["er"]))
            k = blk["end"]
            continue
        if k in insert:
            st = insert[k]
            here = (st["ex"], st["ey"], st["ez"], st["er"])
            for blk in (x for x in bb if x["layer"] == st["layer"]):
                out += [";TYPE:Ironing", "; finishing ironing pass, along the top lines"]
                out += _hop(here, (blk["x"], blk["y"], blk["z"], blk["r"]))
                f, px, py = 1200.0, blk["x"], blk["y"]
                for b2 in lb[blk["start"] + 1:blk["end"]]:
                    out.append(b2)
                    v = dict(re.findall(r"([XYF])(-?[\d.]+)", b2.split(";")[0])) if b2.startswith("G1") else {}
                    f = float(v.get("F", f))
                    if "X" in v or "Y" in v:
                        nx, ny = float(v.get("X", px)), float(v.get("Y", py))
                        secs += math.hypot(nx - px, ny - py) / (f / 60)
                        px, py = nx, ny
                here = (blk["ex"], blk["ey"], blk["ez"], blk["er"])
                secs += 4
                added += 1
            out += _hop(here, (st["ex"], st["ey"], st["ez"], st["er"]))
        out.append(la[k])
        k += 1
    text = "\n".join(out) + "\n"
    m = re.search(r"(; estimated printing time \(normal mode\) = )([^\n]+)", text)
    if m and secs:  # its time in the estimate, so "it prints in" stays true
        total = int(hours(m.group(2)) * 3600 + secs)
        new = (f"{total // 86400}d " if total >= 86400 else "") + f"{total % 86400 // 3600}h {total % 3600 // 60}m {total % 60}s"
        text = text[:m.start(2)] + new + text[m.end(2):]
    a.write_text(text)
    log.info("ironing: %d sliver pass(es) dropped, %d finishing pass(es) added (+%d min)", len(drop), added, secs // 60)
    return added


def _estimates(gcode: Path) -> dict:
    from batsy import slicestore

    return slicestore.estimates(gcode)


MODEL_SETTINGS = Path.home() / ".local/share/batsy/model_settings.json"


def _model_key(model: Path) -> str:
    # "01 Face Shell turned - top 35 mm" is the same model as "01 Face Shell": the fixes kept for it (brim, speeds) follow the cut piece
    return re.sub(r" (?:laid|turned)$", "", re.sub(r" - (?:top|bottom) [\d.]+ mm$", "", Path(model).stem))


def model_settings(model: Path) -> dict:
    try:
        return json.loads(MODEL_SETTINGS.read_text()).get(_model_key(model), {})
    except (OSError, ValueError):
        return {}


def keep_settings(model: Path, overrides: dict | None) -> None:
    """These settings belong to this model now: every later slice of it uses them (None forgets them)."""
    try:
        all_ = json.loads(MODEL_SETTINGS.read_text()) if MODEL_SETTINGS.exists() else {}
    except ValueError:
        all_ = {}
    k = _model_key(model)
    if overrides:
        all_[k] = {**all_.get(k, {}), **overrides}
    else:
        all_.pop(k, None)
    MODEL_SETTINGS.write_text(json.dumps(all_, indent=1))


def usable(models: list[Path]) -> list[Path]:
    """3MFs as STLs of their printable objects, as the project places them (threemf.py: the logo cut-outs, modifiers
    and support blockers never print; a generic loader put the whole mesh file in once per component); anything else as it is."""
    from batsy import threemf

    out = []
    for m in models:
        out += threemf.convert(Path(m)) if Path(m).suffix.lower() == ".3mf" else [Path(m)]
    return out


SLICING = DATA_DIR / "slicing.json"  # what is being sliced right now, for the app's progress card


def _progress(**kw) -> None:
    try:
        cur = json.loads(SLICING.read_text()) if SLICING.exists() else {}
        SLICING.write_text(json.dumps({**cur, **kw}))
    except (OSError, ValueError):
        pass


def slicing_now() -> dict | None:
    """{model, process, started, phase, last_secs} while a slice runs (a stale file, a crash, is ignored after 40 min)."""
    try:
        d = json.loads(SLICING.read_text())
    except (OSError, ValueError):
        return None
    if time.time() - d.get("started", 0) > 2400 or not d.get("model"):
        return None
    return {**d, "elapsed": int(time.time() - d["started"])}


def slice_model(model: Path, process: str | None = None, overrides: dict | None = None, label: str = "",
                filament_overrides: dict | None = None, others: list[Path] | None = None) -> dict:
    """Same as _slice_model, with the slicing shown in the app (name, phase, how long it has been going)."""
    names = plate_name([model, *(others or [])])
    sticky = model_settings(model)  # the fixes kept for this model (the later _slice_model below shadows the one that merged them)
    if sticky:
        overrides = {**sticky, **(overrides or {})}
        label = label or "custom"
    last = None
    try:
        last = json.loads((DATA_DIR / "slice_times.json").read_text()).get(names)
    except (OSError, ValueError):
        pass
    SLICING.write_text(json.dumps({"model": names, "process": process or "", "started": time.time(),
                                   "phase": "Getting it ready", "last_secs": last}))
    t0 = time.time()
    try:
        r = _slice_model(model, process, overrides, label, filament_overrides, others)
        try:
            from batsy import slicestore

            slicestore.register(r)   # every slice is written down once, here
        except Exception:
            log.exception("slicer: not added to the slice index")
        try:
            f = DATA_DIR / "slice_times.json"
            d = json.loads(f.read_text()) if f.exists() else {}
            d[names] = int(time.time() - t0)
            f.write_text(json.dumps(d))
        except (OSError, ValueError):
            pass
        return r
    finally:
        SLICING.unlink(missing_ok=True)


def _slice_model(model: Path, process: str | None = None, overrides: dict | None = None, label: str = "",
                 filament_overrides: dict | None = None, others: list[Path] | None = None) -> dict:
    """Slice model (and `others` with it, all arranged on one plate) with your printer and the process (default
    "nicee"), plus any tweaks on top. Returns {"gcode", "time", "grams", ...}."""
    from batsy import activity

    ms = usable([model, *(others or [])])  # a 3MF is sliced as the STLs of what it prints (threemf.py)
    model, others = ms[0], (ms[1:] or others)
    sticky = model_settings(model)
    if sticky:  # fixes made for this model before (slower travel after a layer shift, a wider brim): kept
        overrides = {**sticky, **(overrides or {})}
        label = label or "custom"
    what = plate_name([model, *(others or [])])
    with _one_at_a_time(what), activity.work(f"Slicing {what}", "slice",
                                             f"Slicing {what} with {process or settings().get('default', 'your preset')} (OrcaSlicer)"):
        _room_for(model)
        return _slice_model(model, process, overrides, label, filament_overrides, others)


# --- heavy slices can't take the laptop down (30 Nov: four 1.8 M-triangle lithophanes at 0.08 mm froze it until it
# rebooted). One slice at a time across every process (the print expert runs `batsy print slice` on its own), only
# with enough free memory, and OrcaSlicer itself capped so a runaway slice is stopped instead of the whole laptop.
SLICE_LOCK = DATA_DIR / "slice.lock"
HUGE = 800_000          # triangles: past this, no shape analysis of our own (the preset decides brim and supports)
NEED_FREE_GB = 2.5      # free memory to start a heavy slice
ORCA_MAX = "4G"         # OrcaSlicer's memory ceiling


class _one_at_a_time:
    def __init__(self, what: str):
        self.what = what

    def __enter__(self):
        import fcntl

        self.f = open(SLICE_LOCK, "w")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.info("slicing %s: waiting for the slice before it to finish", self.what)
            fcntl.flock(self.f, fcntl.LOCK_EX)  # queued behind the one running now
        return self

    def __exit__(self, *exc):
        import fcntl

        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def triangles(model: Path) -> int:
    """A binary STL's triangle count, from its header (0 when unknown)."""
    try:
        if model.suffix.lower() != ".stl":
            return 0
        with open(model, "rb") as f:
            f.read(80)
            n = int.from_bytes(f.read(4), "little")
        return n if model.stat().st_size == 84 + n * 50 else 0
    except OSError:
        return 0


def free_gb() -> float:
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1e6
    except OSError:
        pass
    return 99.0


def _close_cockpit() -> None:
    import os
    import signal

    for pid in (int(x) for x in os.listdir("/proc") if x.isdigit()):
        try:
            cmd = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
        except OSError:
            continue
        if b"batsy.cockpit_window" in cmd:
            os.kill(pid, signal.SIGTERM)
            log.info("closed the cockpit window to make room for a heavy slice")
            time.sleep(3)


def _room_for(model: Path) -> None:
    """A heavy mesh waits (up to 3 minutes) for enough free memory; then it's refused, never forced. (Not when the HP
    slices it: its memory isn't this laptop's.)"""
    host = hp_host()
    if host:
        from batsy.printhost import SSH

        try:
            if subprocess.run([*SSH, host, "true"], capture_output=True, timeout=6).returncode == 0:
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
    tris = triangles(model)
    if tris < 300_000:
        return
    # what this mesh needs: ~1 GB plus its size (the 1.8 M-triangle lithophanes that froze the laptop: the full
    # 2.5 GB; a 363 k one was refused at 1.4 GB free asking for 2.5 too)
    need = min(NEED_FREE_GB, 1.0 + tris / 1_200_000)
    if free_gb() < need:  # the cockpit's web view holds about 1 GB and reopens by itself: make room first
        _close_cockpit()
    end = time.time() + 180
    while free_gb() < need and time.time() < end:
        time.sleep(5)
    if free_gb() < need:
        raise ValueError(f"there isn't enough free memory to slice {model.stem} safely "
                         f"({free_gb():.1f} GB free, it needs {need:.1f} GB). Close Brave or something big and ask again.")


_busy = threading.Lock()  # a slice running (from handle): another request waits its turn instead of piling on


def hp_host() -> str | None:
    """The HP slices (config [slicehost] host): this laptop ran out of memory and heat; the HP has 7 GB and nothing
    else to do. None = slice here."""
    try:
        from batsy.config import Config

        return Config.load().get("slicehost.host") or None
    except (KeyError, TypeError):
        return None


def _on_hp(orca_args: list[str], work: Path, models: list[Path]):
    """OrcaSlicer on the HP with the same settings files: the model and work/*.json go over, the G-code comes back
    into `work`. None if the HP isn't answering (then it's sliced here, as before)."""
    host = hp_host()
    if not host:
        return None
    from batsy.printhost import SSH

    remote = "batsy-slice/work"

    def ssh(cmd: str, timeout: float = 30):
        return subprocess.run([*SSH, host, cmd], capture_output=True, text=True, timeout=timeout, errors="replace")

    try:
        if ssh(f"rm -rf {remote} && mkdir -p {remote}/models ~/batsy-slice/orca-data/system ~/batsy-slice/orca-data/user",
               timeout=8).returncode:
            return None
        names = {}
        for m in models:
            names[str(m)] = f"{remote}/models/{m.name}"
        up = subprocess.run(["scp", "-q", *SSH[1:], *[str(f) for f in work.glob("*.json")], f"{host}:{remote}/"],
                            capture_output=True, timeout=120)
        up2 = subprocess.run(["scp", "-q", *SSH[1:], *[str(m) for m in models], f"{host}:{remote}/models/"],
                             capture_output=True, timeout=600)
        if up.returncode or up2.returncode:
            log.warning("slicing on the HP: copying failed; slicing here")
            return None
        args = []
        for a in orca_args:
            a = names.get(a, a)
            args.append(a.replace(str(work), f"$HOME/{remote}"))
        q = " ".join(f'"{x}"' if x.startswith("$HOME") else shlex.quote(x) for x in args)
        log.info("slicing on the HP")
        _progress(phase="Slicing on the HP")
        p = ssh(f"nice -n 10 flatpak run com.orcaslicer.OrcaSlicer --datadir $HOME/batsy-slice/orca-data {q}", timeout=1800)
        back = subprocess.run(["scp", "-q", *SSH[1:], f"{host}:{remote}/*.gcode", str(work) + "/"], capture_output=True,
                              timeout=300)
        if back.returncode and not list(work.glob("*.gcode")):
            log.warning("slicing on the HP: no G-code came back (%s)", (p.stderr or p.stdout).strip()[-200:])
        return p
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("slicing on the HP failed (%s); slicing here", e)
        return None


def plate_name(models: list[Path]) -> str:
    """'bolt + nut': what's on the plate (a turned copy is still the bolt)."""
    return " + ".join(re.sub(r" (?:laid|turned)$", "", m.stem) for m in models)


def smart(models: list[Path]) -> tuple[dict, list[str]]:
    """Brim and supports decided by each part's shape, not left always on by the preset ("nicee" had an inner +
    outer brim and supports for everything, which filled a nut's threaded hole).
      brim      only for a part that stands on little (a small footprint, or tall and thin), and outside only
      supports  only for real overhangs: faces pointing nearly straight down, above the bed. Thread flanks, chamfers
                and the inside of holes don't count.
    Returns (settings, what was decided, in words)."""
    import math

    import trimesh
    from scipy.spatial import ConvexHull

    brim, support, why, warn = False, 0.0, [], ""
    for m in models:
        try:
            mesh = _placed(trimesh.load(str(m), force="mesh"))
        except Exception:
            continue
        n, a, c = mesh.face_normals, mesh.area_faces, mesh.triangles_center
        v = mesh.vertices[mesh.vertices[:, 2] < 0.3][:, :2]
        try:
            foot = float(ConvexHull(v).volume) if len(v) >= 3 else 0.0
        except Exception:
            foot = 0.0
        h = float(mesh.extents[2])
        if foot < 100 or h > 3.5 * math.sqrt(max(foot, 1)):
            brim = True
        if h > 30 and h > 6 * math.sqrt(max(foot, 1)):  # the flute: 102 mm on 29 mm² came loose and spaghettied
            warn = (f"Careful: {Path(m).stem.replace('_', ' ')} is {h:.0f} mm tall on a {foot:.0f} mm² base, so it will "
                    f"probably get knocked over. Lie it down instead?")
        # overhangs past 50° that hang over a real drop: a thread's flank has the next turn ~1 mm below it (prints
        # fine), a branch or a lip hangs over air (needs support). Rays straight down find what's under each face.
        import numpy as np

        down = np.nonzero((n[:, 2] < -0.77) & (c[:, 2] > 0.4))[0]
        if len(down):
            start = c[down] - np.array([0, 0, 0.05])
            drop = c[down, 2].copy()  # nothing below: down to the bed
            try:
                hits, ray, _ = mesh.ray.intersects_location(start, np.tile([0, 0, -1.0], (len(down), 1)),
                                                            multiple_hits=False)
                for hit, r in zip(hits, ray):
                    drop[r] = min(drop[r], start[r, 2] - hit[2])
            except Exception as e:  # no ray support: count it all (supports on, as the preset had)
                log.debug("support rays: %s", e)
            support += float(a[down][drop > 3].sum())
    # standing well: no full brim, but "mouse ears" (a little brim disc only at corners sharper than 125°) hold the
    # corners down, where a box lifts first. Round parts get none; they snap off.
    out = {"brim_type": ["outer_only"] if brim else ["brim_ears"]}
    if not brim:
        out.update({"brim_width": ["4"], "brim_ears_max_angle": ["125"], "brim_object_gap": ["0.05"]})
    why.append("a brim, outside only (it stands on little)" if brim else "brim ears on the corners (against lifting)")
    # the top: always ironed, with settings that leave it smooth, whichever preset ("fast" had ironing off, "nicee"
    # ironed a spiral top at 15 mm/s and the finish came out patchy). Monotonic top lines iron flat; only flat tops
    # can be ironed at all (a curved top keeps its layer lines). "no ironing" in what you ask still turns it off.
    # The iron is a hot nozzle re-melting the top: at 190° with the fan at 100% a small top cooled before it smoothed
    # (the clamp bodies came out patchy, big tops fine): 30% fan and 20 mm/s while ironing.
    # Ironed properly: the first pass crosses the top layer's lines (90°: it fills the grooves between them; along
    # them it only dragged in them) at 10%, then a light finishing pass along them at 5% (cross_iron): 15% in all, as
    # one good pass has (two 12% passes left ridges). Slivers and rings are left alone (refine_ironing).
    out.update({"ironing_type": ["top"], "ironing_flow": ["10%"], "ironing_speed": ["20"], "ironing_spacing": ["0.1"],
                "ironing_inset": ["0.2"], "ironing_fan_speed": ["30"], "ironing_angle": ["90"], "ironing_angle_fixed": ["0"],
                "top_surface_pattern": ["monotonicline"]})
    why.append("the top ironed")
    if support < 30:
        out["enable_support"] = ["0"]
        why.append("no supports (nothing really overhangs)")
    else:
        why.append(f"supports ({support:.0f} mm² hangs over air)")
    if warn:
        why.append("WARN " + warn)
    return out, why


def _slice_model(model: Path, process: str | None = None, overrides: dict | None = None, label: str = "",
                 filament_overrides: dict | None = None, others: list[Path] | None = None, cross: bool = True) -> dict:
    cmd = command()
    if not cmd:
        raise ValueError("OrcaSlicer isn't installed.")
    if not (PRINTER / "printer.json").exists():
        raise ValueError("I don't have your printer's presets. Send me the printer bundle from Creality Print.")
    pname, pfile = _process_file(process)
    machine = settings().get("machine")
    if machine:  # the printer you really have, from OrcaSlicer's own profiles (your bundle's printer is an S1)
        printer = flatten({"inherits": machine, "name": f"{machine} (Batsy)", "from": "User",
                           "printer_settings_id": f"{machine} (Batsy)"}, "machine")
    else:
        printer = flatten(json.loads((PRINTER / "printer.json").read_text()), "machine")
    # Arc fitting off: OrcaSlicer turned near-straight curves into G2/G3 arcs with radii up to 2 m, and the
    # Ender-5 Pro's Marlin can misread one of those as a full circle and race the head to the bed's edge. That's
    # what shifted tree2 a few mm up (19 Nov). Plain short moves print the same curves safely.
    if max(triangles(m) for m in [model, *(others or [])]) > HUGE:  # (the shape analysis alone is heavy at this size)
        auto, decided = {}, ["a very detailed mesh: brim and supports as the preset has them"]
    else:
        auto, decided = smart([model, *(others or [])])  # brim and supports by shape; what you asked for still wins
    proc = {**flatten(json.loads(pfile.read_text()), "process"), "enable_arc_fitting": ["0"], **auto, **(overrides or {})}
    log.info("slicing %s: %s", plate_name([model, *(others or [])]), "; ".join(decided))
    for cfg in (printer, proc):  # everything is complete now: no "only for printer X" checks against Orca's bundles
        cfg.pop("compatible_printers", None)
        cfg.pop("compatible_printers_condition", None)
    temp = settings().get("nozzle_temp")  # your tested temperature (the temperature tower), over the preset's
    tested = {"nozzle_temperature": [str(temp)], "nozzle_temperature_initial_layer": [str(temp + 5)]} if temp else {}
    # corners lifted: the fan was at 100% from layer 2, chilling the bottom while it still shrinks. Off for 3 layers,
    # full from layer 6.
    gentle = {"close_fan_the_first_x_layers": ["3"], "full_fan_speed_layer": ["6"]}
    fil = {**_filament(printer), **gentle, **tested, **(filament_overrides or {})}
    for k in ("compatible_printers", "compatible_printers_condition", "compatible_prints", "compatible_prints_condition"):
        fil.pop(k, None)
    with _lock:
        work = PRINTER / "work"
        if work.exists():
            shutil.rmtree(work)
        work.mkdir()
        # OrcaSlicer needs to be told what each file is ("Preset type could not be resolved" otherwise)
        (work / "machine.json").write_text(json.dumps({**printer, "type": "machine"}))
        (work / "process.json").write_text(json.dumps({**proc, "type": "process"}))
        files = f"{work / 'machine.json'};{work / 'process.json'}"
        args = [*cmd, "--load-settings", files]
        if fil:
            (work / "filament.json").write_text(json.dumps({**fil, "type": "filament"}))
            args += ["--load-filaments", str(work / "filament.json")]
        args += ["--arrange", "1", "--orient", "0", "--slice", "0", "--outputdir", str(work), str(model),
                 *[str(o) for o in others or []]]  # several models: arranged together on the one plate
        t0 = time.time()
        p = _on_hp(args[len(cmd):], work, [model, *(others or [])])  # the HP slices when it's there (7 GB, cool)
        if p is None:
            if shutil.which("systemd-run"):  # low priority, and a memory ceiling: a runaway slice is stopped, not the laptop
                args = ["systemd-run", "--user", "--scope", "--quiet", "-p", f"MemoryMax={ORCA_MAX}", "-p", "MemorySwapMax=0",
                        "nice", "-n", "10", *args]
            p = subprocess.run(args, capture_output=True, text=True, timeout=1800, errors="replace")
        if p.returncode in (137, -9) and not list(work.glob("*.gcode")):
            raise ValueError(f"it needed more than {ORCA_MAX}B of memory, so I stopped it before it froze the laptop")
        gcodes = sorted(work.glob("*.gcode"))
        if not gcodes:
            tail = (p.stderr or p.stdout).strip().splitlines()[-3:]
            log.warning("slicer failed (%s): %s", p.returncode, " | ".join(tail))
            raise ValueError("OrcaSlicer couldn't slice it" + (f": {tail[-1][:160]}" if tail else "."))
        out_dir = model.parent if model.parent.name == "sliced" else model.parent / "sliced"  # (arrangements live there)
        out_dir.mkdir(exist_ok=True)
        dest = out_dir / f"{plate_name([model, *(others or [])]) if others else model.stem} - {pname}{(' ' + label) if label else ''}.gcode"
        shutil.move(str(gcodes[0]), dest)
    if not cross:  # (only the crossing ironing pass, for the plate being sliced)
        return {"gcode": str(dest)}
    first_secs = time.time() - t0
    # (a heavy model: the finishing pass would slice it all again; designer krippe took minutes, twice)
    if (proc.get("ironing_type") or [""])[0] not in ("", "no ironing") and first_secs < 40:
        try:  # ironed both ways: a second pass across the first
            from batsy import activity

            activity.step("Adding the second ironing pass")
            b = _slice_model(model, process, {**(overrides or {}), "ironing_angle": ["0"], "ironing_angle_fixed": ["0"],
                                              "ironing_flow": ["5%"]}, "xpass", filament_overrides, others, cross=False)
            added = cross_iron(dest, Path(b["gcode"]))
            Path(b["gcode"]).unlink(missing_ok=True)
            if added:
                decided.append("ironed properly: across the top lines, then a light pass along them")
        except Exception as e:
            log.warning("slicer: no second ironing pass (%s)", e)
    result = {"gcode": str(dest), "process": pname + (f" ({label})" if label else ""), "secs": round(time.time() - t0, 1),
              "decided": [d for d, k in zip(decided, ("brim_type", "ironing_type", "enable_support")) if k not in (overrides or {})]
                          + [d for d in decided if d.startswith("ironed properly")],
              "warn": next((d[5:] for d in decided if d.startswith("WARN ")), ""),
              **_estimates(dest)}
    try:  # a picture of the sliced paths, so you can see the slicing
        from batsy import preview

        title = f"{(plate_name([model, *others]) if others else model.stem).replace('_', ' ')} · {result['process']}"
        from batsy import activity

        activity.step("Drawing the slice preview")
        png, paths = preview.both(dest, title)  # (drawn in its own process)
        result["preview"], result["paths"] = str(png), str(paths)
        result["name"] = (plate_name([model, *others]) if others else model.stem).replace("_", " ")
    except Exception as e:
        log.warning("slicer: no preview (%s)", e)
    log.info("sliced %s: %s", model.name, result)
    return result


def hours(t: str) -> float:
    """'16h 45m 3s' / '1d 2h 3m' -> hours."""
    unit = {"d": 24, "h": 1, "m": 1 / 60, "s": 1 / 3600}
    return sum(float(v) * unit[u] for v, u in re.findall(r"(\d+(?:\.\d+)?)\s*([dhms])", t or ""))


def too_long(r: dict, copies: int = 1, limit: float | None = None) -> str:
    """'' unless this print has a time limit (one you gave for it: "under 4 hours") and goes over it."""
    h = hours(r.get("time", ""))
    if not limit or h <= limit:
        return ""
    tip = f" That's over your {limit:g}-hour limit."
    if copies > 1:
        fit = int(limit // (h / copies))
        each = h / copies * fit
        tip += (f" {fit} of them would take about {_say_time(f'{int(each)}h {round(each % 1 * 60)}m')}." if fit >= 1 else
                " Even one is over it: say smaller, or faster.")
    else:
        tip += " Say faster, or a smaller size."
    return tip


def describe(model: Path, r: dict) -> str:
    name = re.sub(r" (?:laid|turned)$", "", r.get("name") or model.stem)
    bits = [f"{name.replace('_', ' ').replace('-', ' ')} {'are' if ' + ' in name else 'is'} sliced"]
    if r.get("time"):
        bits.append(f"it prints in about {_say_time(r['time'])}")
    if r.get("grams"):
        bits.append(f"{round(r['grams'])} grams")
    return ", ".join(bits) + "." + (" " + r["warn"] if r.get("warn") else "")


def _say_time(t: str) -> str:
    """'2h 14m 3s' / '1d 2h 3m' -> '2 hours 14 minutes'."""
    units = {"d": "day", "h": "hour", "m": "minute"}
    parts = [f"{n} {units[u]}{'s' if n != '1' else ''}" for n, u in re.findall(r"(\d+)\s*([dhm])\b", t)]
    return " ".join(parts) or t


# --- voice ----------------------------------------------------------------------------------------------------
SLICE = re.compile(r"^(?:please )?(?:slice|re ?slice)(?: (?P<what>it|this|that|the model|the file|this model|that model|"
                   r"the last (?:model|file|one)|.+?))?(?: (?:with|using|on|in) (?:the )?(?P<proc>[a-z0-9 ]+?)(?: profile| settings| preset)?)?"
                   r"(?: please)?$")
HOW_LONG = re.compile(r"^how (?:long|much time) (?:will|would|does) (?:it|this|that) take to print|"
                      r"^how long (?:is|will be) the print|^how much filament (?:will|does) (?:it|this) (?:take|use|need)")
PROFILES = re.compile(r"^(?:which|what) (?:print(?:ing)? )?(?:profiles|presets|settings) (?:do i have|have i got|are there)")


SAVE = re.compile(r"^(?:please )?(?:save|keep|store) (?:it|this|that|these settings|this preset|the settings) as "
                  r"(?:a |my |the )?(?:new )?(?:preset |profile )?(?:called |named )?(?P<name>[a-z0-9 -]{2,30})$")
KICK = re.compile(r"^(?:please )?(?:slice|re ?slice|make|print)\b")


def handle(app, n: str, model_override: Path | None = None, keep_last: bool = False) -> str | None:
    # "s uh slice it with 0.16 uh layer height" -> "slice it with 0.16 layer height";
    # "don't use fuzzy skin and slice it again" -> "slice it again don't use fuzzy skin" (on top of the last slice)
    n, again = canonical(n)
    lay = bool(LAY.search(n))
    if lay:  # "slice it lying down": an orientation, not a setting for the slicer to plan
        n = re.sub(r"^(?:and|then|,)\s+(?:then\s+)?", "", re.sub(r"\s+", " ", LAY.sub(" ", n)).strip(" ,")) or "slice it"
        n = re.sub(r"\s+(?:in|with|on)(?: the| its)?$", "", n)
        if not KICK.match(n):
            n = "slice it " + n
    from batsy import plate

    said = plate.answer(app, n)  # "2", "as it is", "you pick": how the model sits, then it's sliced
    if said is not None:
        return said
    if plate.waiting() and re.search(r"\b(?:i(?:'ve| have)? )?(?:just )?sent (?:you )?(?:the |some |a |two |2 |three |3 )?"
                                     r"(?:files?|models?|stls?|parts?)\b", n):
        names = " and ".join(m.stem.replace("_", " ") for m in plate.waiting())
        return f"Got them: {names}. Say slice {'them' if len(plate.waiting()) > 1 else 'it'} when you're ready."
    if SHOW.match(n):
        return "Opening the slice in 3D." if show_3d(app) else "I couldn't open the browser."
    if PROFILES.match(n):
        names = processes()
        if not names:
            return "I don't have your printer presets yet. Send me the printer bundle from OrcaSlicer or Creality Print."
        return f"I have {len(names)} print profiles: {', '.join(names)}. {settings().get('default', DEFAULT_PROCESS)} " \
               f"is the default, with {settings().get('filament', 'PLA')}."
    last = getattr(app, "slice_last", None)
    m = RESIZE.match(n)
    generic = ("", "it", "this", "that", "the model", "the last one", "the file", "this file", "that file", "the stl",
               "the 3mf", "the part", "the piece", "the design", "the print", "the object")  # ("the file" went to a PDF)
    if m and (m["what"] or "").strip() in generic or m and _named_model(m["what"]):
        what = (m["what"] or "").strip()
        model = (_named_model(what) if what not in generic else None) \
            or _target(app, None)  # the newest model you sent (mask small, which didn't fit), or the copy made last time
        if model is None or model.suffix.lower() not in (".stl", ".obj", ".3mf"):
            return "Which model? Send me an STL first." if model is None else "I can only resize STL, OBJ or 3MF files."
        try:
            out, said = resize(model, float(m["num"]), m["unit"], m["axis"])
        except Exception as e:
            return f"I couldn't resize it: {e}"
        app.last_file = out
        if re.search(r"\b(?:slice|print)\b", m["rest"] or "") or not re.search(r"\bdon'?t slice|no slicing|just\b", n):
            app._reply(said + ".")
            from batsy import printagent

            keep = ((printagent.recall() or {}).get("process") or "").strip()  # the preset of the slice before it
            return handle(app, f"slice it with {keep}" if keep and keep != settings().get("default") else "slice it", out)
        return said + "."
    m = SAVE.match(n)
    if m and last and last.get("overrides"):
        name = save_process(m["name"].strip(), last["process"], last["overrides"])
        return f"Saved as a new preset, {name}. Say slice it with {name} any time."
    if HOW_LONG.match(n) and last and last.get("result"):
        return describe(Path(last["model"]), last["result"])
    if not (KICK.match(n) or HOW_LONG.match(n)):
        return None
    if n.startswith("make") and not re.match(r"(?:please )?make (?:it|this|that|the (?:model|print|part|last one))\b", n):
        return None  # "make my discovery playlist", "make a note": not a print tweak (those are "make it …")
    copies, n = _copies(n)  # "slice 2 clamp body in one bed": two of them on one plate (the 2 used to be dropped)
    named = resolve_model(n)  # "the iphone stand", "what Karan sent", "the flute Karan sent"
    # "slice it ...", "print this", "make it stronger", or just "slice": the last model. Anything else names a model.
    generic = re.fullmatch(r"(?:please )?(?:re ?slice|slice|print|make)(?: (?:it|this|that|the model|the last one|"
                           r"the last model|again)\b.*)?", n)
    if not generic and len(plate.waiting()) >= 2 and re.fullmatch(r"(?:please )?(?:re ?slice|slice|print) (?:the |all )?"
                                                                 r"(?:both|them|all|these|those|everything)\b.*", n):
        generic = True  # "slice both", "slice them together": what's waiting, on one plate
    if not named and not generic and not n.startswith("make"):
        if re.search(r"\b(?:sent|send|gave|shared)\b|'s (?:file|model|stl)\b", n):
            return "I don't have a model from them yet. Ask them to send it to Batsy, then say slice what they sent."
        return None  # you named something I don't have ("print a calibration test"): not the last model instead
    # "slice it finer" after "put five on the bed": the arrangement you sliced last, not the single original
    last_model = Path(last["model"]) if last and last.get("model") else None
    waiting_now = plate.waiting()
    if waiting_now and generic and not named and not again and not keep_last and model_override is None:
        model_override = waiting_now[-1] if len(waiting_now) == 1 else model_override  # what you just sent, not the last slice
    model = model_override or named or (last_model if last_model and (n.startswith("make") or (generic and last_model.exists()))
                      else None) or _target(app, None)
    if n.startswith("make") and not (last or model):
        return None  # "make it louder": not about printing
    names = processes()
    proc = next((x for x in sorted(names, key=len, reverse=True) if re.search(rf"\b{_name_re(x)}\b", n)), None)
    relative = (n.startswith("make") or again or keep_last) and last  # "make it stronger", "slice it again without X",
    # or choosing a new position for the last slice (keep_last): on top of the last slice's settings
    base_name = proc or (last["process"] if relative else None) or settings().get("default", DEFAULT_PROCESS)
    if model is None:
        return "Which model? Send me an STL or a 3MF first."
    group = plate.waiting()  # sent together and not sliced yet ("slice both": one plate)
    models = [model]
    if len(group) >= 2 and plate.BOTH.search(n):
        models = group
    elif len(group) >= 2 and generic and not named and not relative and model in group:
        names = " and ".join(g.stem.replace("_", " ") for g in group)
        return f"{names[:1].upper() + names[1:]} are waiting. Both on one plate, or one of them? Say slice both, or " \
               f"slice the {group[0].stem.replace('_', ' ')}."
    if any(Path(m).suffix.lower() == ".3mf" for m in models):  # before it asks how it sits: the real pieces, not the project
        try:
            models = usable(models)
            model = models[0]
        except ValueError as e:
            return str(e)
    try:
        base_name, pfile = _process_file(base_name)
    except ValueError as e:
        return str(e)
    base = {**flatten(json.loads(pfile.read_text()), "process"), **((last or {}).get("overrides", {}) if relative else {})}
    wish = re.sub(r"^(?:please )?(?:re ?slice|slice|make|print)\s*(?:it|this|that|the model)?\s*(?:again\s*)?", "", n)
    if proc:  # "with fast" picked the preset called fast: that's not also a wish to go faster
        wish = re.sub(rf"\s*(?:with|using|on|in|from)?\s*(?:the )?(?:my )?{_name_re(proc)}(?: preset| profile| settings)?\b",
                      " ", wish).strip(" ,")
    overrides, notes = plan(wish, base)
    use_claude = not overrides and len(wish.split()) >= 3 and not SLICE.fullmatch(n)
    if not overrides and n.startswith("make") and not use_claude:
        return None
    label = "custom" if overrides or use_claude else ""

    def go(ms: list[Path]) -> str:  # sliced once you've said how each sits (or asked for none of that)
        plate.ASK.clear()  # a new slice: an older "how should it sit?" isn't waiting for an answer any more
        if copies > 1 and len(ms) == 1:
            ms = ms * copies  # "slice 2 clamp body": the same (turned) model twice on one plate
        if _busy.locked():  # already slicing (a double tap, a repeated request): one at a time
            return "I'm already slicing; one moment."
        app._reply(f"Slicing {plate_name(ms).replace('_', ' ')}" + (" on one plate" if len(ms) > 1 else "") + ".")
        threading.Thread(target=run, args=(ms,), daemon=True, name="slicing").start()
        return ""

    def run(ms: list[Path]):
        _busy.acquire()
        try:
            _run(ms)
        finally:
            _busy.release()

    def _run(ms: list[Path]):
        model = ms[0]
        o, why = overrides, notes
        try:
            if use_claude:
                o, why = plan_with_claude(wish, base, getattr(app, "cfg", None))
                if why:
                    app.announce("Tuned: " + "; ".join(why[:4]))
            all_o = {**((last or {}).get("overrides", {}) if relative else {}), **o}
            r = slice_model(model, base_name, all_o, label if all_o else "", others=ms[1:])
            app.slice_last = {"model": str(model), "process": base_name, "overrides": all_o, "result": r,
                              "models": [str(m) for m in ms]}
            plate.done(ms)
            from batsy import vault_capture

            vault_capture.sliced(r, str(model))
            show_3d(app)  # the slicing in 3D: turn it around, scrub through the layers
            app.announce(describe(model, r))
        except Exception as e:
            app.announce(str(e))

    if lay:  # "slice it lying down": Batsy's best way up, no questions
        ms = []
        for m in models:
            m2, said = prepare(m, force=True)
            if said:
                app._reply(said)
            ms.append(m2)
        return go(ms)
    if (relative and not keep_last) or plate.KEEP.search(n) or all(m.stem.endswith((" laid", " turned")) for m in models) \
            or model_override is not None and model_override.stem.endswith((" laid", " turned")):
        return go(models)  # "slice it again …", "as it is", or already turned the way you chose
    return plate.start(app, models, go)  # how should each one sit? (a picture of the options, then your pick)


# who sent it, as the mic hears the names ("slice what current sent" was "what Karan sent")
SENDERS = {"karan": "Karan", "current": "Karan", "karen": "Karan", "kiran": "Karan", "caran": "Karan", "corrin": "Karan",
           "rehaan": "Rehaan", "rehan": "Rehaan", "rayan": "Rehaan", "rihan": "Rehaan", "reyhan": "Rehaan",
           "jonathan": "Jonathan", "i": "Jonathan", "me": "Jonathan", "my": "Jonathan"}


def _words(name: str) -> set[str]:
    """'SingleFlute_F_Sharp_MAJOR' -> {'single', 'flute', 'sharp', 'major'}: CamelCase and _ split, short bits dropped."""
    name = re.sub(r"([a-z])([A-Z])", r"\1 \2", Path(name).stem)
    return {w for w in re.split(r"[^a-zA-Z0-9]+", name.lower()) if len(w) >= 3}


def resolve_model(n: str) -> Path | None:
    """The model you mean: its name ('the flute' finds SingleFlute_F_Sharp_MAJOR), who sent it ('what Karan sent',
    heard as 'current sent'), or both ('the flute Karan sent'). None when nothing fits (then: the last one)."""
    from batsy import received

    who = None
    m = re.search(r"\b(?:that|which|what|the one|whatever) (?P<who>[a-z]+) (?:just )?(?:has )?(?:sent|send|scent|gave|shared)\b|"
                  r"\b(?P<who2>[a-z]+)'?s (?:file|model|stl|part|print|thing)\b|\bfrom (?P<who3>[a-z]+)\b", n)
    if m:
        who = SENDERS.get(m.group("who") or m.group("who2") or m.group("who3") or "")
    said = {w for w in re.findall(r"[a-z0-9]{4,}", n)} - {"slice", "print", "that", "with", "what", "want", "sent", "scent",
                                                          "highest", "quality", "layer", "height", "this", "model", "file",
                                                          "just", "please", "make", "them", "both", "again", "current",
                                                          "karan", "rehaan", "jonathan", "fast", "fine", "nicee", "good"}
    best, score = None, 0
    for r in received.all_rows(limit=300):  # newest first
        p = Path(r["path"])
        if p.suffix.lower() not in MODELS or not p.exists():
            continue
        if who and p.parent.name != who:
            continue
        flat = re.sub(r"[^a-z0-9]", "", Path(r["name"]).stem.lower())  # "iphonestand", "singleflutefsharpmajor"
        hits = sum(1 for w in said if w in flat) + 0.5 * len(said & _words(r["name"]))
        if hits > score:
            best, score = p, hits
        elif who and best is None:
            best = p  # theirs, newest, if no word picks one out
    if best is None:
        best = _named_model(n)
    if best is not None and best.suffix.lower() in (".step", ".stp"):
        best = step_to_stl(best)
    return best


def _sent_by(n: str) -> Path | None:
    """'slice what Karan sent', 'slice Karan's file', 'the model Rehaan sent': that person's newest model."""
    m = re.search(r"\b(?:what|whatever|the (?:file|model|stl|part|thing)s?|the one|that) (?P<who>[a-z]+) (?:just )?(?:has )?"
                  r"(?:sent|send|gave|shared)\b|\b(?P<who2>[a-z]+)'?s (?:file|model|stl|part|print|thing)\b", n)
    if not m:
        return None
    who = SENDERS.get(m.group("who") or m.group("who2") or "")
    if not who:
        return None
    from batsy import received

    for r in received.all_rows(limit=300):  # newest first
        p = Path(r["path"])
        if p.suffix.lower() in MODELS and p.exists() and p.parent.name == who:
            return step_to_stl(p) if p.suffix.lower() in (".step", ".stp") else p
    return None


def _named_model(n: str) -> Path | None:
    """A model you named in what you said ("slice the iphone stand strong")."""
    from rapidfuzz import fuzz

    from batsy import received

    # just the name you said: "slice the mask lying down" -> "mask" (matched inside "mask small 50mm")
    m = re.match(r"(?:please )?(?:re ?slice|slice|print|make)\s+(?:the |my |that |this )?(?P<name>.+?)"
                 r"(?:\s+(?:with|using|at|on|in|and|but|again|without)\b.*)?$", n)
    said = m["name"] if m else n
    if said in ("it", "this", "that", "the model", "the last one", "again"):
        return None
    best, score = None, 0
    for r in received.all_rows(limit=300):  # newest first: ties go to the newest
        if Path(r["path"]).suffix.lower() in MODELS and Path(r["path"]).exists():
            sc = max(fuzz.partial_ratio(received.title(r["name"]), n), fuzz.partial_ratio(said, received.title(r["name"]))
                     if len(said) >= 3 else 0)
            if sc > score:
                best, score = Path(r["path"]), sc
    return best if score >= 88 else None


def _target(app, said: str | None) -> Path | None:
    if said and said not in ("it", "this", "that", "the model", "the file", "this model", "that model") \
            and not said.startswith("the last"):
        from batsy import received

        hits = [h for h in received.search(said) if Path(h[1]["path"]).suffix.lower() in MODELS]
        if hits and hits[0][0] >= 70:
            return Path(hits[0][1]["path"])
        return None  # you named a model I don't have: not the last one instead
    for p in (getattr(app, "last_file", None), getattr(getattr(app, "inbox", None), "last", None)):
        if p and Path(p).suffix.lower() in MODELS and Path(p).exists():
            return Path(p)
    from batsy import received

    for r in received.all_rows(limit=200):
        if Path(r["path"]).suffix.lower() in MODELS and Path(r["path"]).exists():
            return Path(r["path"])
    return None


def step_to_stl(step: Path) -> Path:
    """A STEP (CAD) file -> an STL in millimetres next to it, so positions, supports and slicing all work on a mesh.
    (STEP reads in metres: 0.04 x 0.06 x 0.04 is a 40 x 60 x 40 mm part.) The STEP itself if it can't be read."""
    try:
        import trimesh

        m = trimesh.load(str(step), force="mesh")  # (cascadio reads the CAD)
        if not len(m.faces):
            return step
        if float(max(m.extents)) < 1.0:
            m.apply_scale(1000.0)
        out = step.with_suffix(".stl")
        if out.exists():
            out = step.with_name(f"{step.stem} (mesh).stl")
        from batsy import inbox

        inbox.made(out)
        m.export(str(out))
        x, y, z = (round(float(v)) for v in m.extents)
        log.info("converted %s -> %s (%s x %s x %s mm)", step.name, out.name, x, y, z)
        return out
    except Exception as e:
        log.warning("couldn't read %s: %s", step.name, e)
        return step


def fix_units(model: Path) -> str | None:
    """A model drawn in metres (tree.STL: 0.07 x 0.07 x 0.08 "mm", far too small to have a single layer) is
    rescaled x1000 in place, as slicers offer to. Returns what was done, to say, or None."""
    if model.suffix.lower() not in (".stl", ".obj"):
        return None
    try:
        import trimesh

        m = trimesh.load(str(model), force="mesh")
        if not len(m.faces) or not 0 < float(max(m.extents)) < 1.0:  # under 1 mm across: never a real print
            return None
        m.apply_scale(1000.0)
        m.export(str(model))
    except Exception as e:
        log.warning("checking %s's units: %s", model.name, e)
        return None
    x, y, z = (round(float(v)) for v in m.extents)
    log.info("%s was in metres: scaled to %s x %s x %s mm", model.name, x, y, z)
    return f"{model.stem} was drawn in metres, so I scaled it up: it's {x} by {y} by {z} millimetres."


# "slice it lying down", "lay it flat", "best orientation": pick the orientation for it
LAY = re.compile(r"\b(?:(?:lying|lie|lay|laid|put) (?:it |this |that )?(?:down|flat|on (?:its|the) (?:back|side|face|front))|"
                 r"(?:in |with )?(?:the )?best orientation|orient(?:ed|ate)? (?:it|this|that)?\s*(?:properly|better|right)?|"
                 r"flat on the bed)\b")


def _placed(m):
    """The mesh sitting on the bed (lowest point at z=0)."""
    m = m.copy()
    m.apply_translation([0, 0, -m.bounds[0][2]])
    return m


def _cost(m, outer=None) -> tuple[float, float, float]:
    """(how bad, support needed, footprint mm²) for a mesh already on the bed. Support ~ overhang area x its height
    above the bed (works for hollow shells too, whose inside faces point down whichever way up); a tiny footprint
    (standing on spikes) wobbles and gets knocked."""
    from scipy.spatial import ConvexHull

    n, a, c = m.face_normals, m.area_faces, m.triangles_center
    down = (n[:, 2] < -0.707) & (c[:, 2] > 0.5)
    w = (a * -n[:, 2] * c[:, 2])
    if outer is not None and len(outer) == len(a):
        # a thin shell (a mask, a helmet): supports touching its OUTSIDE leave marks on the face you'll look at, supports
        # inside the hollow cost only plastic (and can't be seen). So the outside counts 5x, the inside 0.4x.
        support = float(w[down & outer].sum() * 5 + w[down & ~outer].sum() * 0.4)
    else:
        support = float(w[down].sum())
    v = m.vertices[m.vertices[:, 2] < 0.6][:, :2]
    try:
        foot = float(ConvexHull(v).volume) if len(v) >= 3 else 0.0  # (a 2-D hull's "volume" is its area)
    except Exception:
        foot = 0.0
    return support * (1.6 if foot < 20 else 1.0), support, foot


def prepare(model: Path, force: bool = False) -> tuple[Path, str | None]:
    """If the model stands badly (on a tiny footprint, or another way up needs far less support), lay it the best way
    up (mesh tidied on the way). Returns (the model to slice, what was done to say): the original when it's fine."""
    if model.suffix.lower() not in (".stl", ".obj") or (model.stem.endswith(" laid") and not force):
        return model, None
    try:
        import numpy as np
        import trimesh

        m = trimesh.load(str(model), force="mesh")
        if not len(m.faces) or len(m.faces) > 600000:
            return model, None
        outer = None  # a thin shell (a mask): supports on its outside count 5x (see plate.options)
        try:
            hull = m.convex_hull
            if m.volume < 0.25 * hull.volume:
                outer = ((m.triangles_center - hull.centroid) * m.face_normals).sum(1) > 0
        except Exception:
            outer = None
        c0, s0, f0 = _cost(_placed(m), outer)
        tries = []
        for axis in ([1, 0, 0], [0, 1, 0]):  # the six ways up of its box...
            for ang in (np.pi / 2, np.pi, -np.pi / 2):
                tries.append(trimesh.transformations.rotation_matrix(ang, axis))
        try:  # ...and the ways it can rest on its own hull
            poses, _ = trimesh.poses.compute_stable_poses(m, n_samples=1, threshold=0.02)
            tries += list(poses[:10])
        except Exception:
            pass
        def _scored(t):
            placed = _placed(m.copy().apply_transform(t))
            c, sp, fo = _cost(placed, outer)
            if outer is not None and placed.extents[2] > 100:  # a tall thin shell wobbles and prints 3x longer
                c *= 1 + (placed.extents[2] - 100) / 80
            return (c, sp, fo)

        (c1, s1, f1), t = min(((_scored(t), t) for t in tries), key=lambda x: x[0][0])
        if not (c1 < 0.6 * c0 or (f0 < 20 and f1 >= 40 and c1 < c0)):
            return model, "It's already about the best way up." if force else None
        m.apply_transform(t)
        if not m.is_watertight:  # tidy what can be tidied (OrcaSlicer repairs the rest)
            m.merge_vertices()
            trimesh.repair.fix_normals(m)
            trimesh.repair.fill_holes(m)
        m = _placed(m)
        out = model.with_name(f"{model.stem} laid.stl")
        from batsy import inbox

        inbox.made(out)  # ours, not something you sent
        m.export(str(out))
        log.info("laid %s down -> %s: support %.0f -> %.0f, footprint %.0f -> %.0f mm²", model.name, out.name, s0, s1, f0, f1)
        why = f"stood on a {f0:.0f} square millimetre footprint" if f0 < 20 else "needed a lot of support"
        less = round(100 * (1 - s1 / s0)) if s0 > 0 else 0
        return out, (f"{model.stem.replace('_', ' ')} {why}, so I turned it the best way up: {less} percent less "
                     f"support, standing on {f1:.0f} square millimetres.")
    except Exception as e:
        log.warning("orienting %s: %s", model.name, e)
        return model, None


def on_arrival(app, files: list[Path]) -> None:
    """Called for every batch that arrives: printer bundles become your presets, models get sliced."""
    for f in files:
        if f.suffix.lower() in (".creality_printer", ".orca_printer") or \
                (f.suffix.lower() == ".zip" and re.search(r"preset|profile|process|filament", f.name, re.I)):
            try:
                got = import_bundle(f)
                app.announce(f"Got your printer presets: {got['printer']}, with {', '.join(got['process'])}.")
            except (OSError, ValueError, zipfile.BadZipFile) as e:
                log.warning("printer bundle %s: %s", f.name, e)
    models = [step_to_stl(f) if f.suffix.lower() in (".step", ".stp") else f for f in files if f.suffix.lower() in MODELS]
    for f in models:
        said = fix_units(f)
        if said:
            app.announce(said)
    if not models or not ready():
        return

    from batsy import plate

    plate.arrived(app, models)  # never sliced on arrival: they wait until you say what to do


_viewer: dict = {}  # the 3D slice window: its process and its throwaway profile


def show_3d(app=None) -> bool:
    """The newest slice in 3D, in its own small browser window on this laptop (the phone app's viewer page, with the
    token). Its own process and profile, so Batsy can close it (and wipe its cache) when the print starts."""
    import shutil as _sh

    from batsy import phone

    port = (getattr(app, "cfg", None) and app.cfg.get("phone.port")) or 8765
    url = f"http://127.0.0.1:{port}/app/slice.html#t={phone.token()}"
    close_3d()  # one at a time: a new slice replaces the old window
    browser = next((b for b in ("brave-browser", "brave", "chromium-browser", "chromium", "google-chrome")
                    if _sh.which(b)), None)
    try:
        if browser:
            profile = DATA_DIR / "viewer3d-profile"
            _viewer["proc"] = subprocess.Popen([browser, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run",
                                                "--no-default-browser-check", "--window-size=1100,760"],
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            _viewer["profile"] = profile
        else:
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def close_3d() -> None:
    """Close the 3D slice window and clear its cache (the print has started: it's done its job)."""
    import os
    import shutil as _sh
    import signal

    p = _viewer.pop("proc", None)
    if p is not None and p.poll() is None:
        try:
            os.killpg(p.pid, signal.SIGTERM)
            p.wait(timeout=5)
        except Exception:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except Exception:
                pass
    profile = _viewer.pop("profile", None) or (DATA_DIR / "viewer3d-profile")
    _sh.rmtree(profile, ignore_errors=True)


SHOW = re.compile(r"^(?:please )?(?:show|open|let me see)(?: me)? (?:the |my )?(?:slic(?:ing|e)|slice preview|preview|"
                  r"toolpaths?|g ?code preview)(?: in 3d)?$|^show (?:me )?(?:it|the print) in 3d$")


_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
          "to": 2, "too": 2, "for": 4}
_NUM = r"(\d{1,2}|two|three|four|five|six|seven|eight|nine|ten)"
def _copies(n: str) -> tuple[int, str]:
    """"slice 2 clamp body in one bed" -> (2, "slice clamp body"); "print three of the wedge", "slice it x4",
    "slice 3 copies of it" too. (1, n) when no count is asked for."""
    verb = r"((?:please )?(?:re ?slice|slice|print|make)(?: me)?)"
    copies = 1
    m = re.match(rf"^{verb} {_NUM}(?: ?x| copies| pieces)?(?: of)?(?: (?:the|them|it|those|these)\b)?\s*(.*)$", n)
    if m:
        copies, n = _WORDS.get(m[2]) or int(m[2]), f"{m[1]} {m[3] or 'it'}".strip()
    else:
        m = re.search(rf"\s*(?:\bx ?|\btimes |,? )?{_NUM}(?: copies| times)?$", n) if re.search(
            rf"(?:\bx ?{_NUM}|{_NUM} (?:copies|times))$", n) else None
        if m:
            copies, n = _WORDS.get(m[1]) or int(m[1]), n[:m.start()].strip()
    n = re.sub(r"\s*\b(?:in|on) (?:one|the same|a single|1) (?:bed|plate)\b", "", n).strip()
    n = re.sub(r"\bbodies\b", "body", n).replace("wedges", "wedge")
    return max(1, min(12, copies)), n


ARRANGE = re.compile(r"\b(?:re-?arrange|arrange|cent(?:er|re)|middle|spread|pack|lay out)\b.*\b(?:objects?|parts?|pieces?|"
                     r"models?|things?|it|them|bed|plate)\b|\b(?:objects?|parts?|pieces?)\b.*\b(?:cent(?:er|re)|middle)\b")


def split_parts(model: Path) -> list[Path]:
    """A file that's really several separate objects (Karan's probe: 4 parts spread edge to edge): each part as its
    own STL, so the slicer can arrange them (one file is one object to it, however far apart its parts are)."""
    import trimesh

    m = trimesh.load(str(model), force="mesh")
    parts = [p for p in m.split(only_watertight=False) if p.volume > abs(m.volume) * 0.002 or p.area > m.area * 0.01]
    if len(parts) < 2:
        return [model]
    out_dir = (model.parent if model.parent.name == "sliced" else model.parent / "sliced") / "parts"
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for i, p in enumerate(parts, 1):
        f = out_dir / f"{model.stem} part {i}.stl"
        p.export(str(f))
        files.append(f)
    return files


def arrange_command(app, n: str) -> str | None:
    """"centre each object on the bed" / "rearrange the parts": split the last model into its parts and slice them
    arranged together in the middle. Says what really happened (it once claimed it had, and hadn't)."""
    if not ARRANGE.search(n) or not re.search(r"\b(?:object|objects|part|parts|piece|pieces|bed|plate|slic|print|"
                                              r"model|models|deepak|probe)", n):
        return None
    from batsy import printagent

    last = printagent.recall()
    if not last or not last.get("model") or not Path(last["model"]).exists():
        return "I don't have a model sliced to rearrange. Send me the file first."
    model = Path(last["model"])
    parts = split_parts(model)
    if len(parts) < 2:
        return f"{model.stem} is one single piece, so there's nothing to spread out. The slicer already puts it in the middle."

    def go():
        try:
            r = slice_model(parts[0], process=last.get("process"), others=parts[1:], label="arranged")
        except Exception as e:
            app.announce(f"I couldn't slice the arranged parts: {e}")
            return
        app.slice_last = {"model": str(parts[0]), "process": last.get("process"), "overrides": {}, "result": r,
                          "others": [str(p) for p in parts[1:]]}
        app.announce(f"{model.stem} is re-sliced with its {len(parts)} parts together in the middle of the bed: "
                     f"{r.get('time', '')}, {round(r.get('grams') or 0)} grams. Say print it when you want it.")

    threading.Thread(target=go, daemon=True, name="arrange").start()
    return f"{model.stem} is {len(parts)} separate parts. I'm slicing them arranged together in the middle of the bed; I'll tell you when it's done."
