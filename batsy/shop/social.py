"""The social calendar (`social_posts`, the site's /instagram page) driven from Batsy, and the publisher.

A post is a row in the ERP's social_posts. Beyond the original columns (date, caption, description, image_url,
linked_models, status) it uses the columns from supabase/migrations/20261210000000_social_publishing.sql:
  format, media[], hashtags, account_id, scheduled_at (UTC), tz, rights_confirmed,
  approval_digest/approved_by/approved_at, publish_state, ig_container_id, ig_media_id, ig_permalink, attempts,
  last_error, published_at.

Lifecycle   draft -> approved (publish_state queued) -> publishing -> published | failed | uncertain -> (reconciled)
            cancelled from anywhere before published.
Approval is bound to a digest of (account, format, caption+hashtags, media URLs, scheduled time). Any edit changes the
digest, so the approval is dropped and the post goes back to draft: what is published is what was approved.
"A post is published" only after Instagram returned a media id (or the reconciliation found it on the account).
"""
import hashlib
import json
import re
import threading
import time
import zoneinfo
from datetime import datetime, timedelta, timezone

from batsy.shop import erp, instagram, sync
from batsy.shop.erp import Denied, receipt

TABLE = "social_posts"
TZ = "Asia/Kolkata"
MAX_ATTEMPTS = 3
_notify = lambda text: None  # set by start(app)
_tick_lock = threading.Lock()


# --- storage (the ERP's social_posts through the gateway) ------------------------------------------------------------------
def get(pid: str) -> dict | None:
    r = sync._req("GET", f"{TABLE}?id=eq.{pid}&select=*") or []
    return _norm(r[0]) if r else None


def _norm(p: dict) -> dict:
    p = dict(p)
    p["media"] = p.get("media") or ([{"url": p["image_url"], "kind": "image"}] if p.get("image_url") else [])
    p["format"] = p.get("format") or "image"
    tags = (p.get("hashtags") or "").strip()
    p["full_caption"] = (p.get("caption") or "") + (("\n\n" + tags) if tags else "")
    return p


def patch(pid: str, fields: dict, only_if: dict | None = None) -> bool:
    """True when the row was updated. `only_if` makes it a compare-and-set (two workers can't both claim a post)."""
    cond = "".join(f"&{k}=eq.{v}" for k, v in (only_if or {}).items())
    r = sync._req("PATCH", f"{TABLE}?id=eq.{pid}{cond}", fields, prefer="return=representation")
    return bool(r) if only_if else True


def digest(p: dict) -> str:
    body = {"account": p.get("account_id"), "format": p.get("format") or "image", "caption": p.get("full_caption") or p.get("caption"),
            "media": [m.get("url") for m in p.get("media") or []], "at": p.get("scheduled_at")}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:24]


# --- time ---------------------------------------------------------------------------------------------------------------------
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def parse_when(text: str, tz: str = TZ, now: datetime | None = None) -> datetime:
    """'2026-12-12 18:00', ISO with offset, 'friday 6pm', 'tomorrow 9:30', 'now' -> aware UTC datetime."""
    zone = zoneinfo.ZoneInfo(tz)
    now = (now or datetime.now(timezone.utc)).astimezone(zone)
    t = (text or "").strip().lower()
    if t in ("now", "asap", "immediately", ""):
        return now.astimezone(timezone.utc)
    try:
        d = datetime.fromisoformat(text.strip())
        return (d if d.tzinfo else d.replace(tzinfo=zone)).astimezone(timezone.utc)
    except ValueError:
        pass
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", t.replace("at ", ""))
    hh, mm = 9, 0
    if m and (m.group(3) or m.group(2) or re.search(r"\bat\b|\d\s*$", t)):
        hh, mm = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3) == "pm" and hh < 12:
            hh += 12
        if m.group(3) == "am" and hh == 12:
            hh = 0
    day = now.date()
    if "tomorrow" in t:
        day = day + timedelta(days=1)
    else:
        for i, name in enumerate(_DAYS):
            if name in t:
                day = day + timedelta(days=(i - now.weekday()) % 7 or (7 if now.replace(hour=hh, minute=mm) <= now else 0))
                break
        else:
            dm = re.search(r"(\d{4})-(\d{2})-(\d{2})", t)
            if dm:
                day = datetime(int(dm[1]), int(dm[2]), int(dm[3])).date()
            elif "tomorrow" not in t:
                raise ValueError(f"I can't read '{text}' as a time: try 'friday 6pm' or '2026-12-12 18:00'.")
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=zone).astimezone(timezone.utc)


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local(p: dict) -> str:
    if not p.get("scheduled_at"):
        return "unscheduled"
    d = datetime.strptime(p["scheduled_at"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    z = zoneinfo.ZoneInfo(p.get("tz") or TZ)
    return d.astimezone(z).strftime("%a %d %b %Y %H:%M ") + (p.get("tz") or TZ)


# --- discovery (not permission to publish) ---------------------------------------------------------------------------------
def find_models(app, actor, topic: str = "", **_):
    import urllib.parse
    import urllib.request

    try:
        with urllib.request.urlopen(f"{sync.SITE}/api/scraper?topic={urllib.parse.quote(topic)}", timeout=120) as r:
            data = json.loads(r.read())
    except Exception as e:
        return receipt("failed", f"The Printables search didn't work: {e}", issues=["scraper_unavailable"])
    rows = data.get("models") if isinstance(data, dict) else data
    rows = [{k: m.get(k) for k in ("title", "creator", "model_url", "image_url", "likes_count")} for m in (rows or [])][:10]
    return receipt("completed", f"{len(rows)} models found. Finding one isn't permission to post its pictures or promote it: "
                   "check the creator's licence, then confirm rights on the post.", record=rows, source="printables via the site")


# --- drafts and edits ---------------------------------------------------------------------------------------------------------
def _fields(f: dict) -> dict:
    out = {k: f[k] for k in ("caption", "description", "format", "media", "hashtags", "linked_models", "account_id", "tz", "image_url") if k in f and f[k] is not None}
    if "media" in out:
        out["media"] = [({"url": m, "kind": "image"} if isinstance(m, str) else m) for m in out["media"]]
        out.setdefault("image_url", out["media"][0]["url"] if out["media"] else None)
    return out


def draft(app, actor, when: str = "", rights_confirmed: bool = False, **f):
    fields = _fields(f)
    if not fields.get("caption"):
        return receipt("failed", "What should the caption say?", issues=["missing_caption"])
    tz = fields.setdefault("tz", TZ)
    at = parse_when(when, tz) if when else None
    acct = instagram.account(fields.get("account_id"))
    fields.setdefault("account_id", acct["id"] if acct else None)
    fields.update(status="draft", publish_state="", rights_confirmed=bool(rights_confirmed), attempts=0,
                  scheduled_at=_iso(at) if at else None, date=(at.astimezone(zoneinfo.ZoneInfo(tz)) if at else datetime.now(zoneinfo.ZoneInfo(tz))).strftime("%Y-%m-%d"))
    fields.setdefault("format", "image")
    row = (sync._req("POST", TABLE, fields, prefer="return=representation") or [{}])[0]
    p = _norm(row)
    erp.audit(actor["name"], "social_draft", f"post:{p.get('id')}", "drafted", erp.new_cid())
    return receipt("drafted", f"Draft saved for {_local(p)}. Not approved, not scheduled.", record=_view(p), source="erp")


def revise(app, actor, id: str = "", when: str = "", rights_confirmed: bool | None = None, **f):
    p = get(id)
    if not p:
        return receipt("failed", "No such post.")
    if p["status"] in ("published", "publishing") or p.get("publish_state") in ("publishing", "published"):
        return receipt("failed", "That post is already live or going out; Instagram's API can't edit published posts.", issues=["unsupported"])
    fields = _fields(f)
    if when:
        fields["scheduled_at"] = _iso(parse_when(when, fields.get("tz") or p.get("tz") or TZ))
        fields["date"] = parse_when(when, fields.get("tz") or p.get("tz") or TZ).astimezone(zoneinfo.ZoneInfo(p.get("tz") or TZ)).strftime("%Y-%m-%d")
    if rights_confirmed is not None:
        fields["rights_confirmed"] = bool(rights_confirmed)
    new = _norm({**p, **fields})
    note = ""
    if p.get("approval_digest") and digest(new) != p["approval_digest"]:
        fields.update(status="draft", publish_state="", approval_digest=None, approved_by=None, approved_at=None)
        note = " The change cancelled the earlier approval: approve it again."
    patch(id, fields)
    return receipt("drafted", "Post updated." + note, record=_view(get(id)), source="erp")


def cancel(app, actor, id: str = "", **_):
    p = get(id)
    if not p:
        return receipt("failed", "No such post.")
    if p.get("publish_state") in ("published",) or p["status"] == "published":
        return receipt("failed", "It's already published; Instagram's API can't delete it. Remove it in the app.", issues=["unsupported"])
    if p.get("publish_state") == "publishing":
        return receipt("failed", "It's being sent to Instagram right now; check in a minute.", issues=["in_flight"])
    if not patch(id, {"status": "cancelled", "publish_state": ""}, only_if={"publish_state": p.get("publish_state") or ""}):
        return receipt("failed", "It started sending just now; check in a minute.", issues=["in_flight"])
    return receipt("completed", "Post cancelled; it won't be published.", record={"id": id})


# --- preview and approval ---------------------------------------------------------------------------------------------------------
def problems(p: dict) -> list[str]:
    bad = instagram.validate(p["format"], p["media"], p["full_caption"])
    if p.get("linked_models") and not p.get("rights_confirmed"):
        bad.append("this post uses a third-party model: confirm you have the creator's permission to post it (rights_confirmed)")
    if not p.get("scheduled_at"):
        bad.append("no time set")
    return bad


def _view(p: dict, conn: dict | None = None) -> dict:
    return {"id": p.get("id"), "status": p.get("status"), "publish_state": p.get("publish_state"), "format": p["format"],
            "caption": p["full_caption"], "media": p["media"], "when": _local(p), "when_utc": p.get("scheduled_at"),
            "account": (conn or {}).get("username") or p.get("account_id"), "digest": digest(p), "approved": bool(p.get("approval_digest")),
            "permalink": p.get("ig_permalink"), "problems": problems(p), "error": p.get("last_error")}


def preview(app, actor, id: str = "", **_):
    p = get(id)
    if not p:
        return receipt("failed", "No such post.")
    conn = instagram.status(p.get("account_id")) if instagram.account(p.get("account_id")) else {"connected": False, "reason": "no account connected"}
    v = _view(p, conn)
    v["connection"] = conn
    issues = v["problems"] + ([] if conn.get("connected") else [f"publishing is disconnected: {conn.get('reason')}"])
    say = (f"{p['format']} to @{v['account']} on {v['when']}: “{p['full_caption'][:140]}” with {len(p['media'])} media item(s)."
           + (" Publishing isn't connected, but the preview and draft work." if not conn.get("connected") else ""))
    return receipt("drafted", say, record=v, issues=issues, source="erp")


def approve(app, actor, id: str = "", token: str = "", confirm_token: str = "", **_):
    token = token or confirm_token
    """Publishing publicly: needs the admin, a clean post, a live matching account, and a confirmation for this exact version."""
    erp.need_admin(actor, "approve a public post")
    p = get(id)
    if not p:
        return receipt("failed", "No such post.")
    if p["status"] in ("published", "cancelled"):
        return receipt("failed", f"That post is {p['status']}.")
    bad = problems(p)
    if bad:
        return receipt("failed", "It can't be approved yet: " + "; ".join(bad), record=_view(p), issues=bad)
    conn = instagram.status(p.get("account_id"))
    if not conn.get("connected"):
        return receipt("failed", f"Instagram isn't connected ({conn.get('reason')}); {conn.get('fix')}. The draft is kept.", issues=["not_connected"], record=_view(p))
    if str(conn["id"]) != str(p.get("account_id")):
        return receipt("failed", "The connected account isn't the one this post was written for.", issues=["account_mismatch"])
    dg = digest(p)
    summ = (f"Publish to @{conn['username']} (public) on {_local(p)}: “{p['full_caption'][:120]}”, {len(p['media'])} {p['format']} item(s)? "
            f"[version {dg[:8]}]")
    c = erp.confirmed("instagram_publish", {"id": id, "digest": dg}, actor, summ, token)
    if c:
        c["record"] = _view(p, conn)
        return c
    now = _iso(datetime.now(timezone.utc))
    patch(id, {"status": "approved", "publish_state": "queued", "approval_digest": dg, "approved_by": actor["name"], "approved_at": now, "last_error": None})
    erp.audit(actor["name"], "social_approve", f"post:{id}", "approved", erp.new_cid(), {"digest": dg})
    return receipt("queued", f"Approved and queued for {_local(p)}. It isn't on Instagram yet.", record=_view(get(id), conn), source="erp")


# --- the publisher ------------------------------------------------------------------------------------------------------------------
def _fail(pid: str, msg: str, state: str = "failed", status: str | None = "failed", **more) -> None:
    f = {"publish_state": state, "last_error": msg[:300], **more}
    if status:
        f["status"] = status
    patch(pid, f)
    _notify(f"Instagram post {pid[:8]}: {msg}")


def publish_one(p: dict, now: float | None = None) -> str:
    """Claim and send one approved post. Returns the resulting publish_state."""
    pid = p["id"]
    if digest(p) != p.get("approval_digest"):  # edited behind the approval: never send
        patch(pid, {"status": "draft", "publish_state": "", "approval_digest": None})
        _notify(f"Post {pid[:8]} changed after approval; it needs approving again.")
        return "needs_approval"
    if p.get("rights_confirmed") is False and p.get("linked_models"):
        _fail(pid, "third-party model rights weren't confirmed")
        return "failed"
    conn = instagram.status(p.get("account_id"))
    if not conn.get("connected") or str(conn["id"]) != str(p.get("account_id")):
        _fail(pid, f"can't publish: {conn.get('reason', 'account mismatch')}. {conn.get('fix', '')}".strip(), state="queued", status=None)
        return "blocked"
    try:
        if instagram.quota(p.get("account_id"))["used"] >= instagram.DAILY_LIMIT:
            return "limit"
    except (instagram.ApiError, instagram.Ambiguous):
        pass
    prev = p.get("publish_state") or "queued"
    if not patch(pid, {"publish_state": "publishing", "attempts": int(p.get("attempts") or 0) + 1}, only_if={"publish_state": prev}):
        return "claimed_elsewhere"  # another worker has it
    acct = instagram.account(p.get("account_id"))
    started = time.time() if now is None else now
    out = instagram.publish(acct, p, lambda **f: patch(pid, f), wait=True)
    o = out["outcome"]
    if o == "published":
        patch(pid, {"status": "published", "publish_state": "published", "ig_media_id": out["media_id"], "ig_permalink": out.get("permalink"),
                    "published_at": _iso(datetime.now(timezone.utc)), "last_error": None})
        _notify(f"Posted to Instagram: {out.get('permalink') or out['media_id']}")
        return "published"
    if o == "processing":
        patch(pid, {"publish_state": "processing"})
        return "processing"
    if o == "uncertain":
        patch(pid, {"publish_state": "uncertain", "last_error": out.get("error"), "last_attempt_at": _iso(datetime.fromtimestamp(started, timezone.utc))})
        return "uncertain"
    if out.get("token_dead"):
        _fail(pid, "Instagram rejected the token: reconnect the account", state="queued", status=None)
        return "blocked"
    again = int(p.get("attempts") or 0) + 1 < MAX_ATTEMPTS and out.get("retry")
    _fail(pid, out.get("error", "failed"), state="queued" if again else "failed", status=None if again else "failed")
    return "queued" if again else "failed"


def reconcile(p: dict) -> str:
    """An uncertain post: look on the account before doing anything else. Never republishes while it might exist."""
    pid = p["id"]
    acct = instagram.account(p.get("account_id"))
    if not acct:
        return "uncertain"
    since = time.time() - 6 * 3600
    if p.get("last_attempt_at"):
        since = datetime.strptime(p["last_attempt_at"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    try:
        hit = instagram.find_published(acct, p, since)
        if hit:
            patch(pid, {"status": "published", "publish_state": "published", "ig_media_id": hit["id"], "ig_permalink": hit.get("permalink"),
                        "published_at": _iso(datetime.now(timezone.utc)), "last_error": None})
            _notify(f"Confirmed on Instagram: {hit.get('permalink') or hit['id']}")
            return "published"
        cid = p.get("ig_container_id")
        st = instagram.container_status(acct, cid) if cid else ""
    except (instagram.ApiError, instagram.Ambiguous):
        return "uncertain"  # still can't tell: leave it, try later
    if st == "PUBLISHED":
        return "uncertain"  # it says published but isn't in the list yet: wait
    # not on the account and not published: it's safe to send again (same container if it's still good)
    if int(p.get("attempts") or 0) >= MAX_ATTEMPTS:
        _fail(pid, "couldn't be confirmed or sent after several tries")
        return "failed"
    patch(pid, {"publish_state": "queued", "ig_container_id": cid if st == "FINISHED" else None})
    return "queued"


def tick(now: float | None = None) -> dict:
    """The scheduler's one pass (also what tests and `batsy shop social tick` call). Durable: all state is in the row."""
    out = {"published": 0, "uncertain": 0, "blocked": 0, "other": 0}
    if not _tick_lock.acquire(blocking=False):
        return out
    try:
        try:
            instagram.refresh_if_due()
        except (instagram.ApiError, instagram.Ambiguous):
            pass
        when = datetime.fromtimestamp(now or time.time(), timezone.utc)
        rows = sync._req("GET", f"{TABLE}?status=eq.approved&select=*") or []
        for r in rows:
            p = _norm(r)
            ps = p.get("publish_state")
            if ps == "uncertain":
                res = reconcile(p)
            elif ps in ("queued", "processing", "") and p.get("scheduled_at") and \
                    datetime.strptime(p["scheduled_at"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc) <= when:
                res = publish_one(p, now)
            else:
                continue
            out[res if res in out else "other"] = out.get(res if res in out else "other", 0) + 1
        return out
    finally:
        _tick_lock.release()


def capability(app, actor, what: str = "", **_):
    msg = instagram.CAPABILITIES.get(what)
    if not msg:
        return receipt("completed", "; ".join(f"{k}: {v}" for k, v in instagram.CAPABILITIES.items()), record=instagram.CAPABILITIES)
    return receipt("failed" if msg.startswith("not") else "completed", f"{what}: {msg}", issues=[] if msg.startswith("supported") else [msg])


def connection(app, actor, **_):
    st = instagram.status()
    q = None
    if st.get("connected"):
        try:
            q = instagram.quota()
        except (instagram.ApiError, instagram.Ambiguous):
            pass
    return receipt("completed" if st.get("connected") else "failed", f"Instagram: " + (f"connected as @{st['username']} ({st['expires_in_days']} days of token left)" if st.get("connected") else f"not connected ({st.get('reason')}). {st.get('fix')}."),
                   record={**st, "quota": q, "accounts": instagram.accounts()}, issues=[] if st.get("connected") else [st.get("reason")])


def calendar(app, actor, days: int = 14, **_):
    rows = [_norm(r) for r in (sync._req("GET", f"{TABLE}?select=*&order=date.asc") or [])]
    today = time.strftime("%Y-%m-%d")
    end = time.strftime("%Y-%m-%d", time.localtime(time.time() + days * 86400))
    rows = [r for r in rows if today <= str(r.get("date")) <= end or r.get("publish_state") in ("uncertain", "processing")]
    return receipt("completed", f"{len(rows)} posts in the next {days} days.", record=[{"id": r["id"], "date": r["date"], "status": r["status"], "publish_state": r.get("publish_state"), "caption": (r["caption"] or "")[:60]} for r in rows], source="erp")


def start(app) -> None:
    global _notify
    _notify = lambda text: getattr(app, "_reply", lambda *_a, **_k: None)(text)

    def loop():
        while True:
            try:
                tick()
            except Exception:
                import logging

                logging.getLogger("batsy.shop").exception("social tick")
            time.sleep(30)
    threading.Thread(target=loop, daemon=True, name="shop-social").start()
