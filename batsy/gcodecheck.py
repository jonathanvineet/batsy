"""Three checks of a sliced G-code before it goes to the printer: slicing makes mistakes too.

    python -m batsy.gcodecheck <file.gcode>        (prints the report; exit 1 if it must not print)

  1. settings   the header OrcaSlicer writes: the right printer, PLA temperatures, Bowden retraction, limits
                the Ender-5 Pro can do (accel, jerk), the filament's melt limit
  2. motion     every move inside the 220 x 220 bed and under 300 mm, layers climbing evenly with none missing,
                the first layer at a sane height
  3. extrusion  the flow of every extruding move (mm3/s): asking the hotend for more than it melts is what makes
                the extruder slip / click and leave gaps; long travels without a retraction (strings); extruding
                before the nozzle is hot; the part cooling fan on

check(path) -> {"ok": bool, "errors": [...], "warnings": [...], "facts": {...}}. ok is False only for errors
(something that would ruin the print or the printer); warnings are said, the print still goes.
"""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path

BED_X, BED_Y, MAX_Z = 220.0, 220.0, 300.0
FIL_AREA = math.pi * (1.75 / 2) ** 2      # mm2 of 1.75 mm filament
MELT_LIMIT = 12.0                          # mm3/s: PLA on the stock Ender-5 Pro hotend (Printer knowledge)
SLIP_MARGIN = 1.15                         # 15 % over the limit: the extruder starts to slip
TRAVEL_STRING_MM = 8.0                     # an unretracted travel longer than this over the part: a string


def _settings(path: Path) -> dict:
    """OrcaSlicer's '; key = value' block (at the end of the file)."""
    out = {}
    with open(path, "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 400_000))
        tail = f.read().decode(errors="replace")
    for m in re.finditer(r"^; ([a-z0-9_]+) = (.*)$", tail, re.M):
        out[m.group(1)] = m.group(2).strip()
    return out


def _num(v: str | None, i: int = 0) -> float | None:
    try:
        return float(str(v).split(",")[i].strip().strip('"'))
    except (TypeError, ValueError, IndexError):
        return None


def check_settings(st: dict) -> tuple[list, list]:
    err, warn = [], []
    if not st:
        return ["no OrcaSlicer settings block: not a G-code Batsy sliced"], []
    if "Ender-5 Pro" not in st.get("printer_settings_id", ""):
        err.append(f"sliced for the wrong printer: {st.get('printer_settings_id')!r}")
    t, t0, bed = _num(st.get("nozzle_temperature")), _num(st.get("nozzle_temperature_initial_layer")), _num(st.get("hot_plate_temp"))
    if t is None or not 180 <= t <= 220:
        err.append(f"nozzle {t} C is outside PLA's 180-220")
    if t0 is not None and not 180 <= t0 <= 225:
        err.append(f"first-layer nozzle {t0} C is outside PLA's range")
    if bed is not None and not 45 <= bed <= 70:
        warn.append(f"bed {bed} C is unusual for PLA (55-65)")
    lh = _num(st.get("layer_height"))
    if lh is None or not 0.06 <= lh <= 0.3:
        err.append(f"layer height {lh} mm doesn't suit a 0.4 nozzle")
    rl, rs = _num(st.get("retraction_length")), _num(st.get("retraction_speed"))
    if rl is not None and not 3 <= rl <= 7:
        warn.append(f"retraction {rl} mm: a Bowden needs 4-6 (strings below, jams above)")
    if rs is not None and rs > 60:
        warn.append(f"retraction speed {rs} mm/s: over 60 grinds the filament on a Bowden")
    if (_num(st.get("z_hop")) or 0) > 0.2:
        warn.append(f"z-hop {st.get('z_hop')} mm: lifts on every travel pull strings on this printer")
    acc = _num(st.get("default_acceleration"))
    try:
        from batsy.config import Config

        limit = float(Config.load().get("printer.max_accel") or 2000)  # [printer] max_accel in config.toml: his call
    except Exception:
        limit = 2000
    if acc is not None and acc > limit:
        err.append(f"acceleration {acc}: more than the Ender-5 Pro's frame and belts take: it shifted a print at 3000 (layer shifts)")
    elif acc is not None and acc > 2000:
        warn.append(f"acceleration {acc}: it shifted a print at 3000; watch the first layers")
    mvs = _num(st.get("filament_max_volumetric_speed"))
    if mvs is not None and mvs > MELT_LIMIT * 1.2:
        warn.append(f"filament melt limit set to {mvs} mm3/s: the stock hotend does about {MELT_LIMIT:g}")
    return err, warn


def check_motion_and_flow(path: Path, st: dict) -> tuple[list, list, list, list, dict]:
    """Passes 2 and 3 in one read of the file (each has its own findings)."""
    m_err, m_warn, f_err, f_warn = [], [], [], []
    x = y = z = e = 0.0
    feed = 1500.0
    abs_xyz, abs_e = True, True
    hot = False
    target = 0.0
    fan_on = False
    layers: list[float] = []
    out_of_bed = slips = strings = cold_extrude = 0
    worst_flow = 0.0
    max_z = 0.0
    lh = _num(st.get("layer_height")) or 0.2
    retracted = False
    feature = ""
    with open(path, errors="replace") as f:
        for raw in f:
            if raw.startswith(";TYPE:"):
                feature = raw[6:].strip()
            line = raw.split(";", 1)[0].strip()
            if raw.startswith(";Z:") or raw.startswith("; Z_HEIGHT:"):
                zz = _num(raw.split(":", 1)[1])
                if zz is not None:
                    layers.append(zz)
            if not line:
                continue
            w = line.split()
            c = w[0].upper()
            args = {}
            for t in w[1:]:
                try:
                    args[t[0].upper()] = float(t[1:])
                except (ValueError, IndexError):
                    pass
            if c in ("G90",):
                abs_xyz = True
            elif c == "G91":
                abs_xyz = False
            elif c == "M82":
                abs_e = True
            elif c == "M83":
                abs_e = False
            elif c == "G92":
                if "E" in args:
                    e = args["E"]
                x, y, z = args.get("X", x), args.get("Y", y), args.get("Z", z)
            elif c in ("M104", "M109"):
                target = args.get("S", target)
                if c == "M109" and target >= 170:
                    hot = True
                if target < 170:
                    hot = False
            elif c == "M106":
                fan_on = fan_on or args.get("S", 255) > 0  # ever on during the print (every file ends with it off)
            elif c in ("G0", "G1"):
                nx = args.get("X", x if abs_xyz else 0.0) if abs_xyz else x + args.get("X", 0.0)
                ny = args.get("Y", y if abs_xyz else 0.0) if abs_xyz else y + args.get("Y", 0.0)
                nz = args.get("Z", z if abs_xyz else 0.0) if abs_xyz else z + args.get("Z", 0.0)
                feed = args.get("F", feed)
                de = 0.0
                if "E" in args:
                    de = args["E"] - e if abs_e else args["E"]
                    e = args["E"] if abs_e else e + args["E"]
                dist = math.dist((x, y, z), (nx, ny, nz))
                if de > 0 and dist > 0.05:  # an extruding move
                    if not (-1 <= nx <= BED_X + 1 and -1 <= ny <= BED_Y + 1):
                        out_of_bed += 1
                    if not hot and target < 170:
                        cold_extrude += 1
                    secs = dist / (feed / 60.0)
                    flow = de * FIL_AREA / secs if secs > 0 else 0
                    worst_flow = max(worst_flow, flow)
                    if flow > MELT_LIMIT * SLIP_MARGIN and dist > 1.0:
                        slips += 1
                    retracted = False
                elif de < 0:
                    retracted = True
                elif de > 0:
                    retracted = False  # deretract / prime
                elif dist > TRAVEL_STRING_MM and z == nz and not retracted and layers and \
                        not re.search(r"infill|Custom", feature, re.I):
                    # (after infill Orca travels inside the part without retracting: any string stays hidden)
                    strings += 1
                if nz > max_z:
                    max_z = nz
                if not (-5 <= nx <= BED_X + 5 and -5 <= ny <= BED_Y + 5):
                    m_err.append(f"a move goes off the bed to X{nx:.1f} Y{ny:.1f}") if len(m_err) < 3 else None
                x, y, z = nx, ny, nz
    # --- pass 2: motion ---
    if max_z > MAX_Z:
        m_err.append(f"goes up to Z {max_z:.1f} mm: taller than the printer's {MAX_Z:g}")
    if out_of_bed:
        m_err.append(f"{out_of_bed} extruding moves land outside the 220 x 220 bed")
    if not layers:
        m_warn.append("no layer markers found: can't check the layers")
    else:
        if not 0.1 <= layers[0] <= 0.35:
            m_err.append(f"first layer at Z {layers[0]:.2f} mm (expected 0.2-0.3)")
        steps = [b - a for a, b in zip(layers, layers[1:])]
        down = [s for s in steps if s < -0.001]
        gaps = [s for s in steps if s > lh * 2.5]
        if down:
            m_err.append(f"{len(down)} layers go downwards: the slice is broken")
        if gaps:
            m_err.append(f"{len(gaps)} gaps between layers (biggest {max(gaps):.2f} mm): missing layers")
    # --- pass 3: extrusion ---
    if cold_extrude:
        f_err.append(f"{cold_extrude} moves extrude before the nozzle is hot")
    if slips > 20:
        f_err.append(f"{slips} moves ask more than {MELT_LIMIT:g} mm3/s (up to {worst_flow:.1f}): the extruder will slip")
    elif slips:
        f_warn.append(f"{slips} short moves near the melt limit (up to {worst_flow:.1f} mm3/s)")
    if strings > 50:
        f_warn.append(f"{strings} long travels without a retraction: strings likely")
    if not fan_on:
        f_warn.append("the part cooling fan is never switched on: overhangs droop, PLA strings")
    facts = {"layers": len(layers), "top_z": round(max_z, 2), "max_flow_mm3s": round(worst_flow, 1),
             "near_limit_moves": slips, "unretracted_travels": strings}
    return m_err, m_warn, f_err, f_warn, facts


def check(path: str | Path) -> dict:
    path = Path(path)
    st = _settings(path)
    s_err, s_warn = check_settings(st)
    m_err, m_warn, f_err, f_warn, facts = check_motion_and_flow(path, st)
    passes = {"settings": (s_err, s_warn), "motion": (m_err, m_warn), "extrusion": (f_err, f_warn)}
    errors = [f"{k}: {x}" for k, (e, _) in passes.items() for x in e if x]
    warnings = [f"{k}: {x}" for k, (_, w) in passes.items() for x in w if x]
    facts.update({"printer": st.get("printer_settings_id"), "process": st.get("print_settings_id"),
                  "nozzle": st.get("nozzle_temperature"), "layer_height": st.get("layer_height")})
    return {"ok": not errors, "errors": errors, "warnings": warnings, "facts": facts,
            "passes": {k: ("fail" if e else "warn" if w else "ok") for k, (e, w) in passes.items()}}


def summary(r: dict) -> str:
    if r["ok"] and not r["warnings"]:
        return "The G-code passed all three checks."
    if r["ok"]:
        return "The G-code passed, with a note: " + "; ".join(w.split(": ", 1)[1] for w in r["warnings"][:2]) + "."
    return "I stopped it: the G-code has a problem: " + "; ".join(e.split(": ", 1)[1] for e in r["errors"][:2]) + "."


if __name__ == "__main__":
    import json

    res = check(sys.argv[1])
    print(json.dumps(res, indent=1))
    print(summary(res))
    sys.exit(0 if res["ok"] else 1)
