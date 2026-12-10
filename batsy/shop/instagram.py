"""Instagram publishing through Meta's official "Instagram API with Instagram Login" (host graph.instagram.com).

Checked against Meta's docs on 2026-12-10 (developers.facebook.com/docs/instagram-platform/content-publishing):
  account      an Instagram professional (business or creator) account; no Facebook Page needed with this login
  scopes       instagram_business_basic, instagram_business_content_publish
  token        short-lived (1 h) -> long-lived (60 days) via GET /access_token?grant_type=ig_exchange_token (needs the app
               secret: server-side only); refreshed via GET /refresh_access_token?grant_type=ig_refresh_token when the
               token is at least 24 h old and not expired
  publish      POST /<ig-id>/media (container) -> GET /<container>?fields=status_code -> POST /<ig-id>/media_publish
  formats      image (JPEG only, <= 8 MB, ratio 4:5..1.91:1), carousel (2-20 items), reel (media_type=REELS, mp4/mov H.264/
               HEVC, 3 s-15 min, <= 300 MB), story (media_type=STORIES; video 3-60 s). Media is fetched by Meta from a
               PUBLIC https URL at publish time.
  limits       50 API-published posts per rolling 24 h (one Meta page says 100; the stricter figure is used),
               GET /<ig-id>/content_publishing_limit shows the usage
  NOT in the API  editing or deleting a published post. Comments, insights and DMs are separate APIs/permissions:
               listed as capabilities below, not implemented here.
The token never leaves this machine: it lives in DATA_DIR/shop/instagram.json (mode 0600) and is never logged.
"""
import calendar
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from batsy.shop import db

VERSION = "v27.0"
HOST = "https://graph.instagram.com"
STORE = db.HOME / "instagram.json"
SCOPES = "instagram_business_basic,instagram_business_content_publish"
DAILY_LIMIT = 50
POLL_EVERY, POLL_FOR = 20, 300  # Meta: about once a minute for up to 5 minutes; a longer wait resumes on the next tick

CAPABILITIES = {
    "publish_image": "supported", "publish_carousel": "supported", "publish_reel": "supported", "publish_story": "supported (professional accounts)",
    "edit_published": "not supported by Instagram's API", "delete_published": "not supported by Instagram's API",
    "comments": "supported by Instagram; not implemented here (separate permission)",
    "insights": "supported by Instagram; not implemented here (separate permission)",
    "dms": "supported by Instagram; not implemented here (Messaging API)",
}


class Ambiguous(Exception):
    """The request may or may not have reached Instagram (a timeout). Never retried blind."""


class ApiError(Exception):
    def __init__(self, msg: str, code: int = 0, sub: int = 0):
        super().__init__(msg)
        self.code, self.sub = code, sub

    @property
    def token_dead(self) -> bool:
        return self.code in (190, 102) or "access token" in str(self).lower()


def transport(method: str, url: str, params: dict | None = None) -> tuple[int, dict]:
    """The only network call. Replaced in tests."""
    data = urllib.parse.urlencode(params).encode() if params and method == "POST" else None
    if params and method == "GET":
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise Ambiguous(str(e)) from e


def _call(method: str, path: str, token: str, params: dict | None = None, versioned: bool = True) -> dict:
    p = dict(params or {})
    p["access_token"] = token
    base = f"{HOST}/{VERSION}" if versioned else HOST
    status, body = transport(method, f"{base}/{path}", p)
    if status >= 400 or "error" in body:
        e = body.get("error") or {}
        raise ApiError(e.get("message") or f"HTTP {status}", int(e.get("code") or status), int(e.get("error_subcode") or 0))
    return body


# --- accounts and tokens ---------------------------------------------------------------------------------------------
def _load() -> dict:
    try:
        return json.loads(STORE.read_text())
    except (OSError, ValueError):
        return {"accounts": {}, "default": None}


def _save(d: dict) -> None:
    db.HOME.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(d))
    os.chmod(STORE, 0o600)


def accounts() -> list[dict]:
    d = _load()
    return [{"id": k, **{x: v for x, v in a.items() if x != "token"}, "default": k == d.get("default")} for k, a in d["accounts"].items()]


def account(ig_id: str | None = None) -> dict | None:
    d = _load()
    k = ig_id or d.get("default")
    a = d["accounts"].get(k) if k else None
    return {"id": k, **a} if a else None


def connect(ig_id: str, username: str, token: str, expires_at: float, make_default: bool = True) -> None:
    d = _load()
    d["accounts"][str(ig_id)] = {"username": username, "token": token, "expires_at": expires_at, "refreshed": time.time()}
    if make_default or not d.get("default"):
        d["default"] = str(ig_id)
    _save(d)


def disconnect(ig_id: str) -> None:
    d = _load()
    d["accounts"].pop(str(ig_id), None)
    if d.get("default") == str(ig_id):
        d["default"] = next(iter(d["accounts"]), None)
    _save(d)


def login_url(app_id: str, redirect: str, state: str) -> str:
    return "https://www.instagram.com/oauth/authorize?" + urllib.parse.urlencode(
        {"client_id": app_id, "redirect_uri": redirect, "response_type": "code", "scope": SCOPES, "state": state})


def exchange_code(app_id: str, app_secret: str, redirect: str, code: str) -> dict:
    """Authorization code -> long-lived token, stored. The app secret is read by the caller from the local env."""
    status, short = transport("POST", "https://api.instagram.com/oauth/access_token",
                              {"client_id": app_id, "client_secret": app_secret, "grant_type": "authorization_code",
                               "redirect_uri": redirect, "code": code})
    if status >= 400 or "access_token" not in short:
        raise ApiError(str(short.get("error_message") or short), status)
    long = _call("GET", "access_token", short["access_token"], {"grant_type": "ig_exchange_token", "client_secret": app_secret}, versioned=False)
    me = _call("GET", "me", long["access_token"], {"fields": "user_id,username"})
    connect(str(me.get("user_id") or short.get("user_id")), me.get("username", ""), long["access_token"],
            time.time() + float(long.get("expires_in", 5184000)))
    return {"id": str(me.get("user_id")), "username": me.get("username")}


def status(ig_id: str | None = None) -> dict:
    """Connected? Whose? How long left? Never says 'connected' without asking Instagram."""
    a = account(ig_id)
    if not a:
        return {"connected": False, "reason": "no account connected", "fix": "connect an Instagram professional account"}
    left = a["expires_at"] - time.time()
    if left <= 0:
        return {"connected": False, "id": a["id"], "username": a.get("username"), "reason": "token expired", "fix": "reconnect the account"}
    try:
        me = _call("GET", "me", a["token"], {"fields": "user_id,username"})
    except ApiError as e:
        return {"connected": False, "id": a["id"], "username": a.get("username"), "reason": "token rejected" if e.token_dead else str(e),
                "fix": "reconnect the account" if e.token_dead else "try again"}
    except Ambiguous as e:
        return {"connected": False, "id": a["id"], "username": a.get("username"), "reason": f"can't reach Instagram: {e}", "fix": "check the internet"}
    if str(me.get("user_id")) != str(a["id"]):
        return {"connected": False, "id": a["id"], "reason": "token belongs to a different account", "fix": "reconnect"}
    return {"connected": True, "id": a["id"], "username": me.get("username") or a.get("username"), "expires_in_days": round(left / 86400, 1)}


def refresh_if_due(ig_id: str | None = None, within_days: float = 10) -> bool:
    a = account(ig_id)
    if not a or a["expires_at"] <= time.time():
        return False
    if a["expires_at"] - time.time() > within_days * 86400 or time.time() - a.get("refreshed", 0) < 86400:
        return False
    r = _call("GET", "refresh_access_token", a["token"], {"grant_type": "ig_refresh_token"}, versioned=False)
    connect(a["id"], a.get("username", ""), r["access_token"], time.time() + float(r.get("expires_in", 5184000)), make_default=False)
    return True


def quota(ig_id: str | None = None) -> dict:
    a = account(ig_id)
    r = _call("GET", f"{a['id']}/content_publishing_limit", a["token"], {"fields": "quota_usage,config"})
    d = (r.get("data") or [{}])[0]
    return {"used": d.get("quota_usage", 0), "total": (d.get("config") or {}).get("quota_total", DAILY_LIMIT)}


# --- what Instagram will accept (checked before anything is sent) ---------------------------------------------------
def validate(fmt: str, media: list[dict], caption: str) -> list[str]:
    bad = []
    if len(caption or "") > 2200:
        bad.append("caption is over 2,200 characters")
    if (caption or "").count("#") > 30:
        bad.append("more than 30 hashtags")
    for m in media:
        u = m.get("url", "")
        if not u.startswith("https://"):
            bad.append(f"{u[:40] or 'a media item'} isn't a public https URL (Instagram fetches it itself)")
    kinds = [m.get("kind", "image") for m in media]
    if fmt == "image":
        if len(media) != 1 or kinds[0] != "image":
            bad.append("an image post needs exactly one image")
        elif not media[0]["url"].lower().split("?")[0].endswith((".jpg", ".jpeg")):
            bad.append("Instagram accepts JPEG images only")
    elif fmt == "carousel":
        if not 2 <= len(media) <= 20:
            bad.append("a carousel needs 2 to 20 items")
        if any(k == "reel" for k in kinds):
            bad.append("reels can't be inside a carousel")
    elif fmt == "reel":
        if len(media) != 1 or kinds[0] not in ("video", "reel"):
            bad.append("a reel needs exactly one video")
    elif fmt == "story":
        if len(media) != 1:
            bad.append("a story is one image or video")
    else:
        bad.append(f"unknown format {fmt!r}: image, carousel, reel or story")
    return bad


# --- publishing: resumable, and never blind about what might already have happened ------------------------------------
def _container_params(fmt: str, m: dict, caption: str, child: bool = False, **o) -> dict:
    p: dict = {}
    video = m.get("kind") in ("video", "reel")
    if child:
        p["is_carousel_item"] = "true"
    if video:
        p["video_url"] = m["url"]
        p["media_type"] = {"reel": "REELS", "story": "STORIES"}.get(fmt, "VIDEO")
        if fmt == "reel":
            p["share_to_feed"] = "true" if o.get("share_to_feed", True) else "false"
    else:
        p["image_url"] = m["url"]
        if fmt == "story":
            p["media_type"] = "STORIES"
    if caption and not child and fmt != "story":
        p["caption"] = caption
    if m.get("alt") and not video:
        p["alt_text"] = m["alt"][:1000]
    return p


def create_container(a: dict, fmt: str, media: list[dict], caption: str, **o) -> str:
    if fmt == "carousel":
        kids = [_call("POST", f"{a['id']}/media", a["token"], _container_params(fmt, m, caption, child=True))["id"] for m in media]
        return _call("POST", f"{a['id']}/media", a["token"], {"media_type": "CAROUSEL", "children": ",".join(kids), "caption": caption})["id"]
    return _call("POST", f"{a['id']}/media", a["token"], _container_params(fmt, media[0], caption, **o))["id"]


def container_status(a: dict, cid: str) -> str:
    return _call("GET", cid, a["token"], {"fields": "status_code"}).get("status_code", "")


def recent_media(a: dict, limit: int = 25) -> list[dict]:
    return _call("GET", f"{a['id']}/media", a["token"], {"fields": "id,caption,permalink,timestamp,media_type", "limit": limit}).get("data", [])


def publish(a: dict, post: dict, save, wait: bool = True) -> dict:
    """Runs the stages for one post. `save(**fields)` persists progress after each stage (container id before publishing),
    so a crash or timeout resumes from the right place. Returns {'outcome': published|processing|failed|uncertain, ...}.
    Raises nothing for Instagram-side problems: they come back as outcomes."""
    try:
        cid = post.get("ig_container_id")
        if not cid:
            cid = create_container(a, post["format"], post["media"], post.get("full_caption") or post.get("caption", ""))
            save(ig_container_id=cid)
        waited = 0
        while True:
            st = container_status(a, cid)
            if st == "FINISHED":
                break
            if st in ("ERROR", "EXPIRED"):
                save(ig_container_id=None)  # a new container next time
                return {"outcome": "failed", "error": f"Instagram said the media was {st.lower()}", "retry": st == "EXPIRED"}
            if st == "PUBLISHED":
                return {"outcome": "uncertain", "error": "container already published; looking for the post"}
            if not wait or waited >= POLL_FOR:
                return {"outcome": "processing"}
            time.sleep(POLL_EVERY)
            waited += POLL_EVERY
        try:
            r = _call("POST", f"{a['id']}/media_publish", a["token"], {"creation_id": cid})
        except Ambiguous as e:
            return {"outcome": "uncertain", "error": f"no answer from Instagram ({e})"}
        mid = r["id"]
        save(ig_media_id=mid)
        link = None
        try:
            link = _call("GET", mid, a["token"], {"fields": "permalink"}).get("permalink")
        except (ApiError, Ambiguous):
            pass  # published is published; the permalink can be filled in later
        return {"outcome": "published", "media_id": mid, "permalink": link}
    except ApiError as e:
        return {"outcome": "failed", "error": str(e), "token_dead": e.token_dead, "code": e.code}
    except Ambiguous as e:
        return {"outcome": "uncertain", "error": f"no answer from Instagram ({e})"}


def find_published(a: dict, post: dict, since: float) -> dict | None:
    """After an uncertain publish: is it there? Matches by caption and a timestamp not before the attempt."""
    want = (post.get("full_caption") or post.get("caption") or "").strip()
    for m in recent_media(a):
        ts = m.get("timestamp", "")
        try:
            t = calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            t = since
        if (m.get("caption") or "").strip() == want and t >= since - 300:
            return m
    return None
