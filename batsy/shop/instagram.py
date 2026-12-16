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
import re
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from batsy.shop import db

VERSION = "v27.0"
HOST = "https://graph.instagram.com"
FB_HOST = "https://graph.facebook.com"
STORE = db.HOME / "instagram.json"
SCOPES = "instagram_business_basic,instagram_business_content_publish,instagram_business_manage_messages"
DAILY_LIMIT = 50
POLL_EVERY, POLL_FOR = 20, 300  # Meta: about once a minute for up to 5 minutes; a longer wait resumes on the next tick

CAPABILITIES = {
    "publish_image": "supported", "publish_carousel": "supported", "publish_reel": "supported", "publish_story": "supported (professional accounts)",
    "edit_published": "not supported by Instagram's API", "delete_published": "not supported by Instagram's API",
    "comments": "supported by Instagram; not implemented here (separate permission)",
    "insights": "supported by Instagram; not implemented here (separate permission)",
    "dms": "replies only: to someone who messaged first (within 24 h) or a private reply to a comment (within 7 days), through the Messaging API (send_reply). Cold DMs to strangers are not allowed by Instagram's API and are not sent",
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
    host = FB_HOST if token.startswith("EAA") else HOST  # a Facebook-login token (EAA...) goes to graph.facebook.com
    base = f"{host}/{VERSION}" if versioned else host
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
        if a["token"].startswith("EAA"):
            me = _call("GET", a["id"], a["token"], {"fields": "username"})
            me["user_id"] = a["id"]
        else:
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
    if not a or a["expires_at"] <= time.time() or a["token"].startswith("EAA"):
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


def send_reply(a: dict, text: str, recipient_id: str = "", comment_id: str = "") -> dict:
    """A DM through the official Messaging API, only as a reply: `recipient_id` (the person who messaged the account, 24 h
    window) or `comment_id` (a private reply to their comment, 7 days). Needs instagram_business_manage_messages. Meta rejects
    anything else (a stranger) with an error, and nothing here tries to get around that."""
    if not (recipient_id or comment_id):
        raise ApiError("a reply needs the person who wrote first (recipient_id) or their comment (comment_id)", 400)
    rec = {"comment_id": comment_id} if comment_id else {"id": recipient_id}
    return _call("POST", f"{a.get('page_id') or a['id']}/messages", a["token"], {"recipient": json.dumps(rec), "message": json.dumps({"text": text[:900]})})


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


def facebook_account(user_token: str) -> dict:
    """From a Facebook-login token: find the Facebook Page that has an Instagram professional account, return that account's
    id, username and the Page token (used for publishing and replies). The Page must be linked to the Instagram account."""
    r = _call("GET", "me/accounts", user_token, {"fields": "id,name,access_token,instagram_business_account{id,username}"})
    for pg in r.get("data", []):
        ig = pg.get("instagram_business_account")
        if ig:
            return {"id": str(ig["id"]), "username": ig.get("username", ""), "token": pg["access_token"], "page_id": str(pg["id"]), "page": pg.get("name", "")}
    raise ApiError("no Facebook Page with a linked Instagram professional account was found for this token", 400)


def inbox(a: dict | None = None, limit: int = 6) -> dict:
    """The Instagram DM inbox of the connected account (through its linked Page): {count, recent: [{user, text, at,
    from_us}]}, newest first. The count is cheap (ids only, up to 500); details come for the latest `limit`. Reading only."""
    a = a or account()
    if not a or not a.get("page_id"):
        raise ApiError("Instagram isn't connected through a Facebook Page, so the DM inbox can't be read", 400)
    path, count, after = f"{a['page_id']}/conversations", 0, None
    for _ in range(10):
        p = {"platform": "instagram", "limit": 50, "fields": "id"}
        if after:
            p["after"] = after
        r = _call("GET", path, a["token"], p)
        count += len(r.get("data", []))
        after = ((r.get("paging") or {}).get("cursors") or {}).get("after")
        if not after or not r.get("data") or not (r.get("paging") or {}).get("next"):
            break
    recent = []
    r = _call("GET", path, a["token"], {"platform": "instagram", "limit": min(limit, 5),
                                        "fields": "id,updated_time,participants,messages.limit(1){message,created_time,from}"})
    for c in r.get("data", []):
        others = [x for x in (c.get("participants") or {}).get("data", []) if str(x.get("id")) != str(a["id"])]
        m = ((c.get("messages") or {}).get("data") or [{}])[0]
        recent.append({"user": (others[0].get("username") if others else "") or "someone", "text": (m.get("message") or "").strip(),
                       "at": c.get("updated_time", ""), "from_us": str((m.get("from") or {}).get("id")) == str(a["id"])})
    return {"count": count, "more": bool(after and count >= 500), "recent": recent}


WAITING = db.HOME / "instagram_waiting.json"


def scan_waiting(a: dict | None = None, max_pages: int = 120) -> dict:
    """Every DM conversation whose last message is from them (not answered by us yet), newest first. Instagram gives no
    'seen' flag, so this is 'unreplied', not 'unopened'. Slow (5 conversations a call), so the result is cached."""
    a = a or account()
    if not a or not a.get("page_id"):
        raise ApiError("Instagram isn't connected through a Facebook Page, so the DM inbox can't be read", 400)
    waiting, total, after, partial = [], 0, None, False
    for _ in range(max_pages):
        p = {"platform": "instagram", "limit": 5, "fields": "id,updated_time,participants,messages.limit(1){message,created_time,from}"}
        if after:
            p["after"] = after
        r = None
        for lim in (5, 3, 2, 1):  # some pages are "too much data" for Instagram: smaller ones go through
            p["limit"] = lim
            try:
                r = _call("GET", f"{a['page_id']}/conversations", a["token"], p)
                break
            except ApiError as e:
                if "reduce the amount" not in str(e):
                    raise
        if r is None:
            partial = True
            break
        for c in r.get("data", []):
            total += 1
            others = [x for x in (c.get("participants") or {}).get("data", []) if str(x.get("id")) != str(a["id"])]
            m = ((c.get("messages") or {}).get("data") or [{}])[0]
            if str((m.get("from") or {}).get("id")) != str(a["id"]):
                waiting.append({"user": (others[0].get("username") if others else "") or "someone",
                                "text": (m.get("message") or "").strip(), "at": c.get("updated_time", "")})
        after = ((r.get("paging") or {}).get("cursors") or {}).get("after")
        if not after or not r.get("data") or not (r.get("paging") or {}).get("next"):
            break
    out = {"t": time.time(), "total": total, "waiting": waiting, "partial": partial}
    WAITING.write_text(json.dumps(out))
    return out


def waiting(max_age: float = 900) -> tuple[dict | None, bool]:
    """(cached result or None, whether a fresh scan was started in the background)."""
    import threading

    try:
        d = json.loads(WAITING.read_text())
    except (OSError, ValueError):
        d = None
    if d and time.time() - d["t"] < max_age:
        return d, False
    if not getattr(waiting, "busy", False):
        waiting.busy = True

        def go():
            try:
                scan_waiting()
            except Exception:
                pass
            finally:
                waiting.busy = False

        threading.Thread(target=go, daemon=True, name="ig-scan").start()
        return d, True
    return d, False


ORDERY = re.compile(r"\b(?:orders?|pay|paid|payment|pannit\w*|price|cost|how much|quote|quotation|rate|amount|advance|gpay|upi|rs\.?|inr|deliver\w*|"
                    r"shipping|ready|when|available|availability|custom|design|stl|file|model|size|colou?r|print\w*|mask|keychain|make|made|"
                    r"need|want|buy|purchase|book\w*|photo|pic|picture|urgent|how long|days?|weeks?|discount|sample|come)\b|\d{3,}|₹", re.I)
PROMO = re.compile(r"featured on our page|recommended topics|collab|promote|followers|giveaway|follow back|sponsor", re.I)


def worth_answering(text: str) -> str:
    """'order' for a message that looks like business, 'promo', or '' (story mention/reply/photo with no text, small talk)."""
    t = (text or "").strip()
    if not t:
        return ""
    if PROMO.search(t):
        return "promo"
    return "order" if ORDERY.search(t) or ("?" in t and len(t.split()) >= 3) else ""
