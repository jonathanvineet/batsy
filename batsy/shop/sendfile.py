"""Files Batsy may put in the company group: "@batsy send the slicer presets", "send the Left Horn timelapse", "send the
gcode for the Face Shell". Only from folders Batsy owns (her presets, the shop's order files, the timelapse films): she
never sends something from anywhere else on the machine. The file goes back in the reply (base64); n8n posts it with WAHA.
"""
import base64
import io
import re
import time
import zipfile
from pathlib import Path

from batsy.config import DATA_DIR

MAX = 15 * 1024 * 1024   # WhatsApp takes more, but n8n and the reply carry it in one piece
PRINTER = DATA_DIR / "printer"
SHOP_FILES = DATA_DIR / "shop" / "files"
FILMS = Path.home() / "Batsy" / "timelapse"
MIME = {".zip": "application/zip", ".json": "application/json", ".gcode": "text/plain", ".stl": "model/stl",
        ".mp4": "video/mp4", ".png": "image/png", ".jpg": "image/jpeg", ".3mf": "model/3mf"}


def _zip(folders: list[tuple[str, Path]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for top, d in folders:
            for f in sorted(d.glob("*.json")):  # (the .bak copies are not presets)
                z.write(f, f"{top}/{f.name}")
    return buf.getvalue()


def presets(kind: str = "all") -> dict | None:
    folders = []
    if kind in ("all", "process"):
        folders.append(("process", PRINTER / "process"))
    if kind in ("all", "filament"):
        folders.append(("filament", PRINTER / "filament"))
    folders = [(t, d) for t, d in folders if d.exists() and any(d.glob("*.json"))]
    if not folders:
        return None
    data = _zip(folders)
    n = sum(len(list(d.glob("*.json"))) for _, d in folders)
    return {"name": "DreamForge slicer presets.zip", "data": data, "mime": "application/zip",
            "about": f"{n} presets (process and filament, for OrcaSlicer / Creality Print: import them from the slicer's preset menu)"}


def _part_files(what: str) -> list[Path]:
    """Files of the shop's orders whose name matches words of the request (gcode, stl, preview)."""
    words = [w for w in re.findall(r"[a-z0-9]+", what.lower()) if len(w) > 2 and w not in
             {"the", "send", "gcode", "stl", "file", "files", "for", "model", "of", "preview", "sliced", "slice"}]
    found = []
    for f in SHOP_FILES.rglob("*"):
        if f.is_file() and f.suffix.lower() in (".gcode", ".stl", ".3mf", ".png") and ".paths" not in f.name:
            if words and all(w in f.name.lower() for w in words):
                found.append(f)
    return sorted(found, key=lambda f: f.stat().st_mtime, reverse=True)


def _photo() -> dict | str:
    """The printer camera right now: the newest full-size layer picture of the running timelapse, else the live preview."""
    import time
    from batsy import timelapse

    path = None
    st = timelapse.active()
    if st:
        shots = sorted(Path(st["dir"]).glob("f*.jpg"))
        if shots:
            path = shots[-1]
    if path is None:
        from batsy.presence import frame_path

        path = frame_path()
    if not path.exists():
        return "The camera has no picture right now."
    data = path.read_bytes()
    if time.time() - path.stat().st_mtime > 600:
        return "The camera's last picture is more than 10 minutes old, so I won't post it as the latest."
    return {"name": "print " + time.strftime("%H%M") + ".jpg", "data": data, "mime": "image/jpeg",
            "about": f"a camera picture of the print ({len(data) // 1024} KB)"}


def pick(what: str) -> dict | str:
    """-> {name, data, mime, about} or a sentence on why not."""
    w = (what or "").lower()
    if re.search(r"preset|profile", w):
        kind = "filament" if "filament" in w and "process" not in w else "process" if "process" in w else "all"
        got = presets(kind)
        return got or "I don't have any presets saved."
    if re.search(r"image|photo|picture|pic\b|snap|how('?s| is) (it|the print)|look(ing)? like|live|camera|cam\b", w) and not re.search(r"time ?lapse|film|video", w):
        return _photo()
    if "invoice" in w:   # an order's invoice PDF: by its code or the customer's name; else the newest one
        from batsy.config import DATA_DIR

        pdfs = sorted((DATA_DIR / "shop" / "files" / "invoices").glob("INV-*.pdf"), key=lambda f: f.stat().st_mtime, reverse=True)
        words = [x for x in re.findall(r"[a-z0-9-]{3,}", w.replace("'s", "")) if x not in {"the", "send", "invoice", "group", "for", "order", "in", "to"}]
        hit = [f for f in pdfs if any(x.upper() in f.name for x in words if x.startswith("pd-"))]
        if not hit and words:
            try:
                from batsy.shop import jobs

                for o in jobs.orders("quote,confirmed,printing,ready,delivered", 300):
                    who = ((o.get("customer") or {}).get("name") or "").lower()
                    if set(words) & set(re.findall(r"[a-z0-9]{3,}", who)):
                        hit = [f for f in pdfs if f.name.startswith(f"INV-{o['code']}-")]
                        break
            except Exception:
                pass
        path = (hit or pdfs or [None])[0]
        if path is None:
            return "There's no invoice made yet."
        size = path.stat().st_size
        return {"name": path.name, "data": path.read_bytes(), "mime": "application/pdf", "about": f"{path.name} ({size // 1024} KB)"}
    if re.search(r"time ?lapse|film|video", w):
        films = sorted(FILMS.glob("*.mp4"), key=lambda f: f.stat().st_mtime, reverse=True)
        words = [x for x in re.findall(r"[a-z0-9]+", w) if x not in {"the", "send", "timelapse", "time", "lapse", "film", "video",
                                                                     "of", "a", "last", "latest", "new", "newest"}]
        named = [f for f in films if words and all(x in f.name.lower() for x in words)]
        f = (named or films or [None])[0]
        path = f
    else:
        found = _part_files(w)
        path = found[0] if found else None
    if not path:
        return f"I don't have a file for {what!r}. Presets, timelapses and the shop's order files are what I can send."
    size = path.stat().st_size
    if size > MAX:
        return f"{path.name} is {size / 1048576:.0f} MB, too big to post in the group in one piece (the limit I use is {MAX // 1048576} MB)."
    return {"name": path.name, "data": path.read_bytes(), "mime": MIME.get(path.suffix.lower(), "application/octet-stream"),
            "about": f"{path.name} ({size / 1048576:.1f} MB)"}


def payload(f: dict) -> dict:
    return {"name": f["name"], "mime": f["mime"], "data": base64.b64encode(f["data"]).decode()}
