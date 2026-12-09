"""Batsy's print expert: talking a print through like a person would, not by rules.

Planning a print ("I need five of these", "16 hours is too much", "I want it in better quality", "it's huge")
goes to Claude with real tools (the `batsy print` command, below) and everything it needs to know: your printer,
your presets, the model's real size, what was sliced last and the conversation so far. It works out what you
mean, notices what matters (a die the size of a fist, a print that runs all night, quality vs time), slices to
check its plan, and tells you the result and the trade-off in a sentence or two; it asks only when there's a real
choice to make. Follow-ups ("make it faster", "no, smaller") stay with it.

  batsy print info [MODEL]       printer, presets (key settings), recent models with sizes, the last slice
  batsy print slice MODEL [--copies N] [--size MM | --scale F] [--process NAME] [--set key=value ...]
                                 scale + arrange copies on the bed, slice, report time / grams (JSON); it becomes
                                 the slice "print it" prints
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

from batsy.config import DATA_DIR

LAST = DATA_DIR / "last_slice.json"

# planning, as opposed to plain printer control ("pause the print", "preheat", "how's the printer")
PLANNING = re.compile(
    r"\b(?:copies|of them|of these|of those|on the bed|fill the bed|scale|scaled|size|smaller|bigger|larger|huge|tiny|"
    r"quality|fine|finer|detail|detailed|smooth|smoother|strong|stronger|sturdy|fast|faster|quicker|quick|layer|layers|"
    r"walls?|infill|ironing|supports?|brim|orientation|lay it|flip it|hours?|too long|takes? (?:too )?long|time|grams|"
    r"filament|cheaper|less plastic|tweak|settings?|preset|profile|dice|dies|die|resolution|mm|millimet|"
    # what went wrong and how to fix it ("it's shrinking, increase the retraction, reslice it upright")
    r"retraction|retract|upright|standing|stand it|on its side|lying|shrink\w*|warp\w*|string\w*|shift\w*|"
    r"curl\w*|adhesion|z ?hop|speed|acceleration|jerk|cooling|fan|temp\w*|re ?slic\w*|again)\b")
PRINTY = re.compile(r"\b(?:print|prints|printed|printing|slice|slices|sliced|slicing|re ?slice\w*|model|models|stl|bed|dice|dies|die|"
                    r"plate|copies|filament|layers?|infill|printer)\b")
NOT_PRINT = re.compile(r"\b(?:what(?:'s| is) the time|what time|volume|music|song|light|alarm|timer|remind)\b")
CONTROL = re.compile(r"\b(?:pause|resume|cancel|stop the print|preheat|cool|home the printer|bed temp|nozzle temp|"
                     r"how'?s the printer|printer status|motors? off|what'?s printing|print it|print that|print them)\b")


def wants(n: str, app=None) -> bool:
    """Is this about planning a print (for the expert), rather than a plain printer command?"""
    from batsy import slicer

    if slicer.explicit(n):  # "slice it with 0.16 layer height": an instruction, not a question; Batsy does it
        return False
    if CONTROL.search(n) and not re.search(r"\b(?:but|faster|slower|quality|smaller|bigger|instead)\b", n):
        return False
    if NOT_PRINT.search(n) or re.match(r"(?:hey |ok |so )?(?:batsy )?(?:please )?(?:remember|don'?t forget|keep in mind|"
                                        r"note (?:that|down)|jot|write down|i(?:'m| am) (?:learning|studying))\b", n):
        return False  # a note to keep (even about 3D design): memory and the brain, not the print expert
    if app is not None and time.time() - getattr(app, "print_asked_t", 0) < 240 and len(n.split()) <= 25 \
            and not re.match(r"(?:stop|cancel|never ?mind|forget it)\b", n):
        return True  # it just asked you something ("want three instead?"): this is the answer
    recent = app is not None and time.time() - getattr(app, "print_talk_t", 0) < 300  # mid-conversation about a print
    sliced = recall()  # or something was sliced in the last two hours (survives a restart): "make it 50 mm" is about it
    recent = recent or bool(sliced and time.time() - (sliced.get("t") or 0) < 7200)
    return bool(PLANNING.search(n) and (PRINTY.search(n) or recent and re.search(r"\b(?:it|them|this|that|those|these|all)\b", n)))


BRIEF = """You are Batsy's 3D printing expert, talking with Jonathan (an engineering student, he knows his way \
around a printer) by voice. Think like a friend who prints a lot, not like a form: work out what he really \
wants, notice what matters, and say it naturally.

He said: "{request}"

His printer, presets, recent models and the last slice:
{info}

Tools (Bash): `batsy print info [MODEL]` and `batsy print slice MODEL [--copies N] [--size MM] [--scale F] \
[--process NAME] [--set key=value ...]` (scales the longest side to --size, arranges copies on the bed, slices with \
his printer + preset + your --set overrides, prints JSON with hours, grams and sizes; that slice becomes the one \
"print it" prints). Settings use OrcaSlicer keys, e.g. layer_height=0.12, wall_loops=3, sparse_infill_density=15%, \
sparse_infill_pattern=gyroid, ironing_type=top, outer_wall_speed=40, enable_support=1, brim_width=5.
How to work:
- Use common sense about the object: a die is about 16-20 mm, a keychain 40-60 mm, a phone stand fits a phone. \
If a model is clearly the wrong size for what it is, say so and fix it (or ask, if you can't tell).
- Weigh quality against time and plastic like a person would. Long prints are fine if he wants them; if he \
complained about time, find the real fix (smaller, fewer copies, a sensible layer height, less infill on small \
parts) and say what it costs in quality. If he wants better quality, pick settings that actually show on that \
object (finer layers for curves and small text, ironing for flat tops, slower outer walls), not everything at once.
- Slice to check your plan before you answer; try an alternative if the first one misses what he asked for.
- Never print anything yourself, never change his saved presets, never run git.
Reply as Batsy, out loud, in at most TWO short sentences and under 35 words: what you did with the time and grams,
then the one trade-off that matters or one question if there's a real choice. He finds long answers tiring: no
explanations he didn't ask for, no markdown, no lists, no settings jargon.
{context}"""


def ask(request: str, context: str = "", on_text=None, cfg=None, timeout: int = 600) -> str:
    """Claude, with the print tool, on this request (and the conversation so far)."""
    from batsy import claude_code

    from batsy import slicer
    from batsy.learning import norm

    batch = just_sent() if BATCH.search(norm(request)) else []
    model = None if batch else slicer.resolve_model(slicer.canonical(norm(request))[0])  # "the flute Karan sent"
    info = _info(str(model) if model else None)
    if batch:  # "slice all four of the files I sent": those, not the last slice (it re-sliced the flute instead)
        context = (f"THE FILES HE MEANS ({len(batch)}, just sent): " + "; ".join(f"{m.name} ({m})" for m in batch)
                   + ". Slice EACH of these separately, one after another (never two at once: they're heavy), "
                     "with the settings he asked for. Not the last slice, not any other model.\n") + context
        if any(_is_litho(m) for m in batch):
            context = ("These are LITHOPHANES (thin plates, light shines through): start from his `litho` preset "
                       "(solid walls, made for them), keep them standing upright as they are, and put only what he "
                       "asked on top (his layer height, slower walls, a wider brim than the preset's).\n") + context
    elif model:  # (without this it took "the last model": the camera stand, when he'd asked for Karan's flute)
        context = (f"THE MODEL HE MEANS: {model.name} ({model}). Slice THIS file, not the last one or another "
                   f"recent model.\n") + context
    return claude_code.run(BRIEF.format(request=request, info=json.dumps(info)[:6000], context=context),
                           "print: " + request[:40], cwd=Path.home() / "Batsy", timeout=timeout, on_text=on_text,
                           cfg=cfg, args=["--allowedTools", "Read,Bash(batsy print:*)", "--add-dir",
                                          str(Path.home() / "Batsy")])


# --- the tool ---------------------------------------------------------------------------------------------------------
KEYS = ("layer_height", "wall_loops", "top_shell_layers", "bottom_shell_layers", "sparse_infill_density",
        "sparse_infill_pattern", "ironing_type", "enable_support", "support_type", "brim_width", "outer_wall_speed",
        "inner_wall_speed", "sparse_infill_speed", "travel_speed", "seam_position", "fuzzy_skin")


def _brief_preset(name: str) -> dict:
    from batsy import slicer

    try:
        _, f = slicer._process_file(name)
        p = slicer.flatten(json.loads(f.read_text()), "process")
        return {k: (p[k][0] if isinstance(p.get(k), list) and len(p[k]) == 1 else p.get(k)) for k in KEYS if k in p}
    except Exception:
        return {}


BATCH = re.compile(r"\b(?:all|both|each|every|these|those|them|the (?:files|models|ones)|(?:two|three|four|five|six|\d) "
                   r"(?:of )?(?:the |my |them|files|models|stls?))\b|\bfiles? (?:that )?i (?:just )?sent\b")


def _is_litho(m: Path) -> bool:
    """A lithophane: "litho" in the name, or a thin plate (under 6 mm one way, over 40 mm the other two)."""
    if "litho" in m.stem.lower():
        return True
    got = _stl_header(m) if m.suffix.lower() == ".stl" else None
    if not got:
        return False
    a, b, c = sorted(got[1])
    return a < 6 and b > 40 and c > 40


def just_sent(minutes: float = 90) -> list[Path]:
    """The models that arrived in the last hour and a half (waiting to be sliced first), newest last."""
    from batsy import plate, printplan

    cut = time.time() - minutes * 60
    out = [m for m in plate.waiting() if m.exists()]
    for m in printplan._received_models()[:12]:
        if m.exists() and m.stat().st_mtime > cut and m not in out and not m.stem.endswith((" laid", " turned")):
            out.append(m)
    return out


def _stl_header(path: Path) -> tuple[int, list[float]] | None:
    """A binary STL's triangle count and size without loading it all as a mesh (lithophanes: 88 MB, 1.8 M triangles)."""
    import numpy as np

    try:
        with open(path, "rb") as f:
            f.read(80)
            n = int.from_bytes(f.read(4), "little")
        if path.stat().st_size != 84 + n * 50:
            return None  # ASCII STL
        rec = np.memmap(path, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), mode="r", offset=84,
                        shape=(n,))
        v = np.asarray(rec["v"]).reshape(-1, 3)
        return n, [round(float(x), 1) for x in (v.max(0) - v.min(0))]
    except (OSError, ValueError):
        return None


def _model_info(path: Path) -> dict:
    import trimesh

    from batsy import printweight

    if path.suffix.lower() == ".stl" and path.stat().st_size > 20_000_000:  # big: measured from the file, not loaded
        got = _stl_header(path)
        if got:
            return {"name": path.stem, "path": str(path), "size_mm": got[1], "triangles": got[0], "heavy": True}
    m = trimesh.load(str(path), force="mesh")
    est = printweight.estimate(m)
    return {"name": path.stem, "path": str(path), "size_mm": [round(float(v), 1) for v in m.extents],
            "triangles": int(len(m.faces)), "watertight": bool(m.is_watertight), "est_print_g": est["print_g"]}


def _info(model: str | None) -> dict:
    from batsy import printplan, slicer

    s = slicer.settings()
    out = {"printer": {"machine": s.get("machine"), "bed_mm": [220, 220, 300], "nozzle_mm": 0.4,
                       "filament": s.get("filament"), "nozzle_temp_c": s.get("nozzle_temp"),
                       "default_preset": s.get("default")},
           "presets": {p: _brief_preset(p) for p in slicer.processes()},
           "recent_models": [], "last_slice": recall()}
    for p in printplan._received_models()[:6]:
        try:
            out["recent_models"].append(_model_info(p))
        except Exception:
            out["recent_models"].append({"name": p.stem, "path": str(p)})
    if model:
        out["model"] = _model_info(Path(model).expanduser())
    return out


def remember(d: dict) -> None:
    """The newest slice, shared with the running Batsy ("print it" prints this one)."""
    LAST.write_text(json.dumps({**d, "t": time.time()}))


def recall() -> dict | None:
    try:
        d = json.loads(LAST.read_text())
        r = dict(d.get("result") or {})
        from batsy.config import WORKSPACE

        absolute = lambda x: str(WORKSPACE / x) if x and not str(x).startswith("/") else x  # noqa: E731
        d["model"] = absolute(d.get("model"))  # stored relative to ~/Batsy: "print it" checked them from Batsy's own
        for k in ("gcode", "preview", "paths"):  # folder, missed them, and re-sliced on plain settings
            if r.get(k):
                r[k] = absolute(r[k])
        return {"model": d.get("model"), "others": [absolute(x) for x in d.get("others") or []],  # (a plate of parts)
                "process": d.get("process"), "overrides": d.get("overrides"),
                "copies": d.get("copies"), "each_mm": d.get("each_mm"), "hours": d.get("hours"),
                "time": r.get("time"), "grams": r.get("grams"), "gcode": r.get("gcode"), "t": d.get("t"), "result": r}
    except (OSError, ValueError):
        return None


def _slice(a) -> dict:
    from batsy import printplan, slicer
    from batsy.config import Config

    model = Path(a.model).expanduser()
    if not model.exists():
        raise SystemExit(json.dumps({"error": f"no such file: {model}"}))
    overrides = {}
    for kv in a.set or []:
        k, _, v = kv.partition("=")
        overrides[k.strip()] = [v.strip()]
    if overrides:  # the print expert's fixes stay with the model (a re-slice from the position card lost them)
        slicer.keep_settings(model, overrides)
    path, info = model, {"copies": 1}
    if a.copies > 1 or a.size or a.scale:
        plan = {"copies": a.copies, **({"target_mm": a.size} if a.size else {}), **({"scale": a.scale} if a.scale else {})}
        path, info = printplan.prepare(model, plan, Config.load())
    r = slicer.slice_model(path, a.process, overrides, "x" + str(info["copies"]) if info["copies"] > 1 else
                           ("custom" if overrides else ""))
    out = {"model": str(path), "original": str(model), "process": r["process"], "overrides": overrides,
           "copies": info["copies"], "each_mm": info.get("each"), "hours": round(slicer.hours(r.get("time", "")), 2),
           "time": r.get("time"), "grams": r.get("grams"), "metres": r.get("metres"), "gcode": r.get("gcode")}
    remember({"model": str(path), "process": r["process"], "overrides": overrides, "copies": info["copies"],
              "each_mm": info.get("each"), "hours": out["hours"], "result": r})
    return out


def cli(argv: list[str]) -> None:
    p = argparse.ArgumentParser(prog="batsy print")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("info")
    i.add_argument("model", nargs="?")
    s = sub.add_parser("slice")
    s.add_argument("model")
    s.add_argument("--copies", type=int, default=1)
    s.add_argument("--size", type=float, help="longest side, mm")
    s.add_argument("--scale", type=float, help="factor, e.g. 0.5")
    s.add_argument("--process", help="preset name")
    s.add_argument("--set", action="append", help="key=value (OrcaSlicer setting)")
    a = p.parse_args(argv)
    try:
        print(json.dumps(_info(a.model) if a.cmd == "info" else _slice(a), indent=1))
    except ValueError as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(1)


YOURSELF = re.compile(r"\b(?:you slice it|slice it yourself|you do it|without claude|leave claude|not claude|no claude)\b"
                      r"|^(?:just |simply |only |um |uh |so )*(?:re)?slice (?:what|the files?|the models?|the things?|those|"
                      r"them|everything|all(?: of)?(?: the)?(?: files| models)?|that|the one|it)? ?(?:what |that |which )?"
                      r"(?:[a-z]+) (?:just )?"
                      r"(?:sent|said|send|shared|gave|uploaded)(?: (?:me|you|us))?\b")


def slice_without_claude(app, text: str, why: str = "Claude isn't available right now") -> str | None:
    """Claude is out (its usage ran out last night and "slice the file I sent, highest quality" got silence three
    times): Batsy's own slicer does it. The newest file you were sent, the preset your words ask for; orientation,
    supports and brim are its usual own choices. None when there's nothing to slice."""
    import threading

    from batsy import printplan, slicer

    files = printplan._received_models()
    if not files:
        return None
    # whose files: a sender named in the request ("slice what Rehaan sent"), and everything they sent together
    # (Rehaan's clamp came as 3 parts at once: all on one plate), else the newest batch
    t = text.lower()
    who = next((f.parent.name for f in files if re.search(rf"\b{re.escape(f.parent.name.lower())}\b", t)), None)
    if who is None and re.search(r"\b(?:i|me) (?:just )?(?:sent|send|shared|uploaded)\b|\bmy (?:file|model)", t):
        from batsy.local_brain import who as owner  # "the file I sent": your own folder

        me = (owner(app.cfg).get("user") or "").lower()
        who = next((f.parent.name for f in files if f.parent.name.lower() == me), None)
    mine = [f for f in files if who is None or f.parent.name == who] or files
    newest = mine[0].stat().st_mtime
    batch = [f for f in mine if newest - f.stat().st_mtime < 600][:6]
    model, others = batch[0], batch[1:]
    presets = slicer.processes()
    want = ("fineeee" if re.search(r"\b(?:highest|best|finest|fine|high quality|detail|smooth|perfect)\b", t) else
            "fast" if re.search(r"\b(?:fast|quick|quickly|draft|rough)\b", t) else None)
    process = want if want in presets else slicer.settings().get("default")
    what = (f"{model.parent.name}'s {len(batch)} parts" if others else model.stem).replace("_", " ")

    def go():
        try:
            r = slicer.slice_model(model, process=process, others=others)
        except Exception as e:
            app.announce(f"I couldn't slice {what}: {e}")
            return
        app.slice_last = {"model": str(model), "process": process, "overrides": {}, "result": r,
                          **({"others": [str(o) for o in others]} if others else {})}
        app.announce(f"{what} {'are' if others else 'is'} sliced with {process}: {r.get('time', '')}, {round(r.get('grams') or 0)} grams. "
                     f"Say print it when you want it.")

    threading.Thread(target=go, daemon=True, name="slice-no-claude").start()
    return f"{why}: I'm slicing {what} myself with {process}{' together on one plate' if others else ''}. I'll tell you when it's done."
