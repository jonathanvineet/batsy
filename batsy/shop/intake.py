"""One door for every file that belongs to an order, whichever route it came by (the website's bucket, a file in the group, the
Mac, voice, the app's upload). Every route calls attach(); none of them decides by itself what a file is.

  a model (STL, 3MF, OBJ, STEP)   -> a part of the order, measured and sliced in the background (the same file twice = one part)
  a zip                           -> every model inside, one by one (nothing outside the zip's own folder is ever written)
  a photo / picture               -> kept with the order as a reference (what the customer wants it to look like), never a model
  a G-code file                   -> kept with the order (already sliced elsewhere); it does not become a part
  anything else                   -> a plain sentence saying what is accepted

It returns what happened in words a person can be told, so no route has to make its own message up.
"""
import logging
import shutil
import zipfile
from pathlib import Path

from batsy.shop import db, quote

log = logging.getLogger("batsy.intake")
PICTURES = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif")
MAX_ZIP_FILES = 40
MAX_UNPACKED = 400 * 1024 * 1024


def attach(order_id: int, src: Path, who: str = "Batsy", source: str = "", qty: int = 1, options: dict | None = None) -> dict:
    """-> {"ok", "kind": model|zip|reference|gcode|rejected, "parts": [part...], "duplicate": bool, "say": str}. Never raises."""
    src = Path(src)
    suf = src.suffix.lower()
    try:
        if not src.is_file():
            return _r(False, "rejected", say=f"No file at {src}.")
        o = db.get("orders", order_id)
        if not o:
            return _r(False, "rejected", say="No such order.")
        if suf in quote.MODELS:
            part = quote.add_part(order_id, src.name, src=src, options=options, qty=qty)
            dup = bool(part.pop("duplicate", False))
            _event(who, source, o, f"{part['name']} {'was already on it' if dup else 'attached'}")
            return _r(True, "model", [part], dup, f"{part['name']} {'is already on ' if dup else 'attached to '}{o['code']}.")
        if suf == ".zip":
            return _zip(order_id, src, o, who, source, qty, options)
        if suf in PICTURES:
            d = db.order_dir(order_id) / "reference"
            d.mkdir(exist_ok=True)
            dest = _free(d, src.name)
            shutil.copy2(src, dest)
            _event(who, source, o, f"reference picture {dest.name} kept")
            return _r(True, "reference", say=f"{dest.name} kept with {o['code']} as a reference picture (not a model).")
        if suf in (".gcode", ".gco", ".g"):
            d = db.order_dir(order_id) / "gcode"
            d.mkdir(exist_ok=True)
            dest = _free(d, src.name)
            shutil.copy2(src, dest)
            _event(who, source, o, f"G-code {dest.name} kept")
            return _r(True, "gcode", say=f"{dest.name} (already sliced) kept with {o['code']}. It is not a model, so nothing is re-sliced.")
        return _r(False, "rejected", say=f"{src.name}: I take STL, 3MF, OBJ or STEP models (or a zip of them); pictures are kept as references.")
    except ValueError as e:
        return _r(False, "rejected", say=str(e))
    except Exception as e:
        log.exception("intake: %s", src)
        return _r(False, "rejected", say=f"{src.name}: couldn't attach it ({str(e)[:80]}). Nothing was changed.")


def _r(ok: bool, kind: str, parts: list | None = None, dup: bool = False, say: str = "") -> dict:
    return {"ok": ok, "kind": kind, "parts": parts or [], "duplicate": dup, "say": say}


def _event(who: str, source: str, o: dict, what: str) -> None:
    db.event(who, "file", f"{o['code']}: {what}" + (f" (from {source})" if source else ""), f"order:{o['id']}")


def _free(d: Path, name: str) -> Path:
    name = quote.safe_name(name)
    dest, i = d / name, 1
    while dest.exists():
        dest = d / f"{Path(name).stem} ({i}){Path(name).suffix}"
        i += 1
    return dest


def _zip(order_id: int, src: Path, o: dict, who: str, source: str, qty: int, options: dict | None) -> dict:
    parts, skipped, dups, total = [], 0, 0, 0
    tmp = db.order_dir(order_id) / ".unzip"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(src) as z:
            for m in z.infolist()[:MAX_ZIP_FILES * 4]:
                name = Path(m.filename).name   # only the file's own name: a path inside the zip is never followed
                if m.is_dir() or not name or Path(name).suffix.lower() not in quote.MODELS:
                    skipped += 1
                    continue
                total += m.file_size
                if total > MAX_UNPACKED or len(parts) + dups >= MAX_ZIP_FILES:
                    return _r(False, "zip", parts, say=f"{src.name} is too big to unpack here.")
                out = tmp / quote.safe_name(name)
                with z.open(m) as fi, open(out, "wb") as fo:
                    shutil.copyfileobj(fi, fo)
                got = attach(order_id, out, who, source, qty, options)
                if got["ok"] and got["parts"]:
                    (parts if not got["duplicate"] else []).extend(got["parts"])
                    dups += 1 if got["duplicate"] else 0
    except zipfile.BadZipFile:
        return _r(False, "rejected", say=f"{src.name} is not a readable zip.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not parts and not dups:
        return _r(False, "zip", say=f"{src.name} has no STL, 3MF, OBJ or STEP model inside.")
    return _r(True, "zip", parts, False, f"{len(parts)} model(s) from {src.name} attached to {o['code']}"
              + (f" ({dups} already there)" if dups else "") + ".")
