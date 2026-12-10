"""DreamForge website CMS from Batsy: `dreamforge_products` and their pictures in the `Website_Showcase_pics` bucket.

Everything goes through PrintDesk's database gateway (sync._req / the storage path), the way the site's own CMS page
does. Nothing live changes without a preview and a confirmation bound to exactly what the preview showed.
A picture is uploaded first, the row written second; if the row fails, the new picture is removed (unless another
product already uses that file). Deleting a product only removes its picture when no other product points at it.
"""
import mimetypes
import os
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path

from batsy.shop import erp, sync
from batsy.shop.erp import receipt

BUCKET = "Website_Showcase_pics"
FIELDS = ("title", "category", "description", "dimensions", "base_price", "is_available", "featured", "sort_order", "span_class", "image_url")
MAX_IMAGE = 15 * 1024 * 1024
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


def public_base() -> str:
    from batsy.shop import db

    u = db.setting("supabase_url") or (sync.creds() or {}).get("url") or os.environ.get("NEXT_PUBLIC_SUPABASE_URL", "")
    return u.rstrip("/")


def public_url(name: str) -> str:
    return f"{public_base()}/storage/v1/object/public/{BUCKET}/{urllib.request.quote(name)}"


def _name_of(url: str | None) -> str | None:
    marker = f"/{BUCKET}/"
    return urllib.request.unquote(url.split(marker, 1)[1]) if url and marker in url else None


def _http(method: str, url: str, data: bytes | None = None, headers: dict | None = None) -> tuple[int, bytes]:
    """Replaceable in tests. The gateway adds the real key; this never holds one."""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _storage(method: str, name: str, data: bytes | None = None, ctype: str = "") -> int:
    base = f"{sync.SITE}/api/db/storage/v1/object/{BUCKET}/{urllib.request.quote(name)}"
    code, _ = _http(method, base, data, {"Content-Type": ctype} if ctype else {})
    return code


def products() -> list[dict]:
    return sync._req("GET", "dreamforge_products?select=*&order=sort_order.asc") or []


def referenced(name: str, except_id: str = "") -> list[str]:
    return [p["id"] for p in products() if _name_of(p.get("image_url")) == name and p["id"] != except_id]


def find(ref: str) -> tuple[dict | None, dict | None]:
    from batsy.shop import _fuzz as fuzz

    rows = products()
    scored = sorted(((fuzz.token_set_ratio(ref.lower(), (p["title"] or "").lower()), p) for p in rows), key=lambda t: -t[0])
    hits = [p for s, p in scored if s >= 80 and s >= scored[0][0] - 5]
    if len(hits) == 1:
        return hits[0], None
    if not hits:
        return None, receipt("failed", f"No product matches '{ref}'.", issues=["not_found"])
    return None, receipt("failed", "Which product? " + "; ".join(p["title"] for p in hits[:6]), record={"choices": [p["id"] for p in hits]}, issues=["ambiguous"])


def _clean(fields: dict) -> dict:
    out = {k: v for k, v in fields.items() if k in FIELDS}
    if "base_price" in out:
        out["base_price"] = float(out["base_price"])
    return out


def _image_ok(path: str) -> tuple[Path | None, str]:
    p = Path(path).expanduser()
    if not p.is_file():
        return None, f"No picture at {path}."
    if p.suffix.lower() not in IMAGES:
        return None, "Pictures must be JPG, PNG, WebP or GIF."
    if p.stat().st_size > MAX_IMAGE:
        return None, "That picture is over 15 MB."
    return p, ""


def listing(app, actor, query: str = "", **_):
    rows = [p for p in products() if query.lower() in (p["title"] or "").lower()]
    return receipt("completed", f"{len(rows)} products on the site.", record=[{k: p.get(k) for k in ("id", "title", "category", "base_price", "is_available", "image_url")} for p in rows], source="erp")


def prepare(app, actor, action: str = "create", ref: str = "", image: str = "", from_order: str = "", **fields):
    """The preview: the exact row and picture that would go live. Writes nothing."""
    fields = _clean(fields)
    cur = None
    if action in ("update", "delete"):
        cur, bad = find(ref)
        if bad:
            return bad
    if from_order:  # a listing from an order / model: its title and size as a starting point
        o, bad = erp.pick(from_order)
        if bad:
            return bad
        fields.setdefault("title", o["title"])
    if action == "create":
        fields.setdefault("is_available", True)
        for need in ("title", "category"):
            if not fields.get(need):
                return receipt("failed", f"A product needs a {need}.", issues=[f"missing_{need}"])
    img = None
    if image:
        img, why = _image_ok(image)
        if not img:
            return receipt("failed", why, issues=["bad_image"])
        fields["image_url"] = "(uploaded on approval)"
    pv = {"action": action, "product": {**(cur or {}), **fields}, "picture": str(img) if img else (cur or {}).get("image_url"),
          "id": (cur or {}).get("id")}
    if action == "delete":
        pv["picture_kept"] = bool(cur and _name_of(cur.get("image_url")) and referenced(_name_of(cur["image_url"]), cur["id"]))
    r = receipt("drafted", f"Preview — {action} product '{pv['product'].get('title')}'" + (f" with picture {img.name}" if img else "") + ". Nothing is live yet.",
                record=pv, source="erp")
    r["_params"] = {"action": action, "id": pv["id"], "fields": fields, "image": str(img) if img else ""}
    return r


def publish(app, actor, token: str = "", confirm_token: str = "", **kw):
    token = token or confirm_token
    """Apply a preview. The token only works for exactly the parameters previewed."""
    erp.need_admin(actor, "change the website")
    pre = prepare(app, actor, **kw)
    if pre["state"] != "drafted":
        return pre
    params = pre["_params"]
    summ = pre["say"].replace("Nothing is live yet.", "This goes live on the website.")
    c = erp.confirmed("cms", params, actor, summ, token)
    if c:
        c["record"] = pre["record"]
        return c
    act, pid, fields = params["action"], params["id"], dict(params["fields"])
    uploaded = None
    issues = []
    try:
        if params["image"]:
            p = Path(params["image"])
            uploaded = f"{secrets.token_hex(6)}_{int(time.time())}{p.suffix.lower()}"
            code = _storage("POST", uploaded, p.read_bytes(), mimetypes.guess_type(p.name)[0] or "image/jpeg")
            if code >= 300:
                uploaded = None
                return receipt("failed", f"The picture upload failed ({code}); nothing was changed.", issues=["upload_failed"])
            fields["image_url"] = public_url(uploaded)
        old_img = None
        if act == "create":
            row = (sync._req("POST", "dreamforge_products", fields, prefer="return=representation") or [{}])[0]
            say = f"'{fields.get('title')}' is on the website."
        elif act == "update":
            old_img = _name_of((sync._req("GET", f"dreamforge_products?id=eq.{pid}&select=image_url") or [{}])[0].get("image_url"))
            sync._req("PATCH", f"dreamforge_products?id=eq.{pid}", fields, prefer="return=minimal")
            row, say = {"id": pid}, f"Product updated on the website."
        elif act == "delete":
            old_img = _name_of((sync._req("GET", f"dreamforge_products?id=eq.{pid}&select=image_url") or [{}])[0].get("image_url"))
            sync._req("DELETE", f"dreamforge_products?id=eq.{pid}", prefer="return=minimal")
            row, say = {"id": pid}, "Product removed from the website."
        else:
            return receipt("failed", "create, update or delete.")
    except Exception as e:
        if uploaded and not referenced(uploaded):  # the row didn't go in: don't leave the new file behind
            try:
                _storage("DELETE", uploaded)
            except Exception:
                issues.append(f"couldn't remove the orphan picture {uploaded}")
        erp.audit(actor["name"], "cms", f"product:{pid}", f"failed: {e}", erp.new_cid())
        return receipt("failed", f"The site refused the change ({e}); nothing is live.", issues=issues)
    if old_img and old_img != _name_of(fields.get("image_url")) and not referenced(old_img, pid or ""):
        try:
            _storage("DELETE", old_img)
        except Exception:
            issues.append(f"old picture {old_img} left in the bucket")
    erp.audit(actor["name"], "cms", f"product:{row.get('id') or pid}", act, erp.new_cid(), {"fields": list(fields)})
    return receipt("completed", say, record=row, source="erp", issues=issues)
