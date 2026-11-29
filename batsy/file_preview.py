"""Previews for the website's Files tab: a small picture of any received file, and a mesh for its 3D viewer.

  thumb(path)   PNG: photos shrunk, models (STL/OBJ/3MF/STEP) drawn shaded in Batsy yellow, a PDF's first page.
  mesh(path)    an STL for /app/model.html (the three.js viewer): STLs as they are, STEP/OBJ/3MF converted once.

Everything is made once and kept in DATA_DIR/previews (keyed by the file's path, size and time). Huge meshes (the
88 MB lithophanes) are read straight from the file and drawn from a sample of their triangles: no big mesh in memory.
"""
import hashlib
import logging
import shutil
import subprocess
import threading
from pathlib import Path

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.preview")
CACHE = DATA_DIR / "previews"
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic"}
MODELS = {".stl", ".obj", ".3mf", ".step", ".stp", ".ply"}
TEXT = {".txt", ".md", ".json", ".csv", ".log", ".gcode", ".py", ".yaml", ".yml"}
_draw = threading.Lock()  # matplotlib's pyplot isn't thread-safe (the web server is)


def kind(path: Path) -> str:
    s = path.suffix.lower()
    return ("image" if s in IMAGES else "model" if s in MODELS else "pdf" if s == ".pdf" else
            "text" if s in TEXT else "other")


def _key(path: Path, tag: str) -> Path:
    st = path.stat()
    h = hashlib.sha1(f"{path}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:16]
    CACHE.mkdir(parents=True, exist_ok=True)
    return CACHE / f"{h}.{tag}"


def thumb(path: Path) -> Path | None:
    """A small PNG for the list (None when there's nothing to show for this kind of file)."""
    k = kind(path)
    if k not in ("image", "model", "pdf"):
        return None
    out = _key(path, "png")
    if out.exists():
        return out
    try:
        if k == "image":
            from PIL import Image, ImageOps

            with Image.open(path) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((360, 360))
                im.save(out, "PNG")
        elif k == "pdf":
            if not shutil.which("pdftoppm"):
                return None
            subprocess.run(["pdftoppm", "-png", "-f", "1", "-l", "1", "-scale-to", "360", "-singlefile", str(path),
                            str(out.with_suffix(""))], capture_output=True, timeout=60)
        else:
            _draw_model(path, out)
    except Exception as e:
        log.info("preview %s: %s", path.name, e)
        return None
    return out if out.exists() else None


def _triangles(path: Path, limit: int = 160_000):
    """(N, 3, 3) triangles, at most `limit` of them (an even sample of a huge mesh)."""
    import numpy as np

    if path.suffix.lower() == ".stl":
        with open(path, "rb") as f:
            f.read(80)
            n = int.from_bytes(f.read(4), "little")
        if path.stat().st_size == 84 + n * 50:  # binary STL: straight from the file
            rec = np.memmap(path, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), mode="r",
                            offset=84, shape=(n,))
            return np.asarray(rec["v"][::max(1, n // limit)], dtype=np.float32)
    import trimesh

    m = trimesh.load(str(path), force="mesh")
    if path.suffix.lower() in (".step", ".stp") and float(max(m.extents)) < 1.0:
        m.apply_scale(1000.0)  # STEP reads in metres
    tri = m.triangles
    return tri[::max(1, len(tri) // limit)]


def _lithophane(path: Path, out: Path) -> bool:
    """A lithophane (a thin plate whose thickness is a photo) drawn as it looks lit from behind: thin = bright.
    False when it isn't one."""
    import numpy as np

    v = _triangles(path, limit=10**9).reshape(-1, 3)  # every vertex (memory-mapped for a binary STL)
    ext = v.max(0) - v.min(0)
    t = int(np.argmin(ext))
    a, b = [i for i in range(3) if i != t]
    if not (ext[t] < 8 and ext[a] > 30 and ext[b] > 30):
        return False
    W = 320
    H = max(40, int(W * ext[b] / ext[a])) if ext[b] < ext[a] * 3 else W
    x = ((v[:, a] - v[:, a].min()) / (ext[a] + 1e-9) * (W - 1)).astype(int)
    y = ((v[:, b].max() - v[:, b]) / (ext[b] + 1e-9) * (H - 1)).astype(int)
    # thickness at each spot: the deepest point minus the shallowest along the thin axis
    hi = np.full((H, W), -np.inf, np.float32)
    lo = np.full((H, W), np.inf, np.float32)
    np.maximum.at(hi, (y, x), v[:, t])
    np.minimum.at(lo, (y, x), v[:, t])
    thick = np.where(np.isfinite(hi), hi - lo, np.nan)
    m, M = np.nanpercentile(thick, 2), np.nanpercentile(thick, 98)
    light = 1 - np.clip((thick - m) / (M - m + 1e-9), 0, 1)  # thin lets the light through
    light = np.nan_to_num(light, nan=0.0)
    from PIL import Image, ImageFilter

    rgb = (np.dstack([light * 255, light * 236, light * 205])).astype(np.uint8)  # warm, like a lamp behind it
    im = Image.fromarray(rgb).filter(ImageFilter.MedianFilter(3))
    im.thumbnail((360, 360))
    im.save(out, "PNG")
    return True


def _draw_model(path: Path, out: Path) -> None:
    import numpy as np

    if path.suffix.lower() == ".stl" and path.stat().st_size > 5_000_000 and _lithophane(path, out):
        return
    tri = _triangles(path)
    if not len(tri):
        return
    with _draw:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from mpl_toolkits.mplot3d.art3d import Poly3DCollection

        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-9
        # lit from both sides: a thin plate (a lithophane) faces sideways and its back would be black
        light = np.array([0.55, -0.6, 0.6]) / np.linalg.norm([0.55, -0.6, 0.6])
        shade = 0.38 + 0.62 * np.abs(n @ light)
        col = np.c_[shade * 1.0, shade * 0.76, shade * 0.06, np.ones(len(shade))]  # Batsy yellow, shaded
        mn, mx = tri.reshape(-1, 3).min(0), tri.reshape(-1, 3).max(0)
        c, r = (mn + mx) / 2, max(float((mx - mn).max()) / 2, 1e-3)
        fig = plt.figure(figsize=(3.2, 3.2), facecolor="#0d0f13")
        ax = fig.add_subplot(projection="3d", facecolor="#0d0f13")
        ax.add_collection3d(Poly3DCollection(tri, facecolors=col, edgecolor="none"))
        ax.set_xlim(c[0] - r, c[0] + r)
        ax.set_ylim(c[1] - r, c[1] + r)
        ax.set_zlim(c[2] - r, c[2] + r)
        ax.view_init(22, -55)
        ax.set_axis_off()
        ax.set_position([0, 0, 1, 1])
        ax.set_box_aspect(None, zoom=1.2)
        fig.savefig(out, dpi=100, facecolor=fig.get_facecolor())
        plt.close(fig)


def mesh(path: Path) -> Path | None:
    """An STL the 3D viewer can open: the file itself, or a converted copy (STEP in millimetres)."""
    s = path.suffix.lower()
    if s == ".stl":
        return path
    if s not in MODELS:
        return None
    out = _key(path, "stl")
    if not out.exists():
        try:
            import trimesh

            m = trimesh.load(str(path), force="mesh")
            if s in (".step", ".stp") and float(max(m.extents)) < 1.0:
                m.apply_scale(1000.0)
            m.export(str(out))
        except Exception as e:
            log.info("preview mesh %s: %s", path.name, e)
            return None
    return out
