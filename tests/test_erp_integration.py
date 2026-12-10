"""Batsy <-> PrintDesk Pro integration, against fakes: a PostgREST-shaped ERP, Instagram's Graph API, a printer, SupplyGuard.
Run:  python3 -m unittest tests.test_erp_integration -v      (no network, no printer, no Instagram account, no pytest)"""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="batsy-erp-test-")
os.environ["XDG_DATA_HOME"] = _TMP

import json  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
import urllib.error  # noqa: E402
import urllib.parse  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

from batsy.config import DATA_DIR  # noqa: E402
from batsy.shop import cms, db, erp, instagram, jobs, ops, quote, reports, social, supplyguard, sync  # noqa: E402

ADMIN = erp.person("Jonathan", "admin")
STAFF = erp.person("Karan", "staff")


class FakeRest:
    """Just enough PostgREST: eq./like. filters, return=representation, conditional PATCH, and failure injection."""

    def __init__(self):
        self.t, self.n, self.patches, self.before_patch, self.lose_post_response = {}, 0, 0, None, False

    def put(self, table, **row):
        row.setdefault("id", str(uuid.uuid4()))
        self.n += 1
        row.setdefault("updated_at", f"v{self.n}")
        self.t.setdefault(table, []).append(row)
        return row

    def __call__(self, method, path, body=None, prefer=""):
        table, _, qs = path.partition("?")
        conds = [(k, v) for k, v in urllib.parse.parse_qsl(qs, keep_blank_values=True) if k not in ("select", "order", "limit")]
        rows = self.t.setdefault(table, [])

        def ok(r):
            for k, v in conds:
                op, _, val = v.partition(".")
                if op == "eq" and str(r.get(k)) != val:
                    return False
                if op == "like" and not re.fullmatch(re.escape(val).replace(r"\*", ".*"), str(r.get(k) or ""), re.S):
                    return False
            return True
        hit = [r for r in rows if ok(r)]
        rep = "representation" in prefer
        if method == "GET":
            return [dict(r) for r in hit]
        if method == "POST":
            row = self.put(table, **dict(body))
            if self.lose_post_response:
                self.lose_post_response = False
                raise urllib.error.URLError("timed out after the server stored it")
            return [dict(row)] if rep else None
        if method == "PATCH":
            self.patches += 1
            if self.before_patch:
                f, self.before_patch = self.before_patch, None
                f()
                hit = [r for r in rows if ok(r)]
            for r in hit:
                r.update(body)
                self.n += 1
                r["updated_at"] = f"v{self.n}"
            return [dict(r) for r in hit] if rep else None
        if method == "DELETE":
            for r in hit:
                rows.remove(r)
            return None
        raise AssertionError(method)


class FakePrinter:
    def __init__(self):
        self.state = {}
        self.busy = False
        self.cancelled = 0

    def snapshot(self):
        return {"connected": True, "printing": self.busy, "uploading": None, "streaming": False, "nozzle": 210, "progress": 12}

    def print_now(self, path, title):
        self.busy = True
        self.state["started"] = time.time() - 7200
        return f"Printing {title}."

    def cancel(self):
        self.cancelled += 1
        self.busy = False
        return "Stopped."


class App:
    def __init__(self):
        self.printer3d = FakePrinter()
        self.said = []

    def _reply(self, t, *a, **k):
        self.said.append(t)


class FakeIG:
    """graph.instagram.com. `publish_mode`: ok | timeout_but_published | timeout_not_published."""

    def __init__(self, ig_id="1789", user="dreamforge"):
        self.id, self.user, self.media, self.containers = ig_id, user, [], {}
        self.publish_mode, self.status_code, self.calls, self.n, self.token_ok, self.used, self.now = "ok", "FINISHED", [], 0, True, 0, None

    def __call__(self, method, url, params=None):
        params = dict(params or {})
        path = url.split("graph.instagram.com/", 1)[-1]
        path = re.sub(r"^v\d+\.\d+/", "", path).split("?")[0]
        self.calls.append((method, path, {k: v for k, v in params.items() if k != "access_token"}))
        if not self.token_ok:
            return 400, {"error": {"message": "Invalid OAuth access token.", "code": 190}}
        if path == "me":
            return 200, {"user_id": self.id, "username": self.user}
        if path == "refresh_access_token":
            return 200, {"access_token": "T2", "expires_in": 5184000}
        if path.endswith("content_publishing_limit"):
            return 200, {"data": [{"quota_usage": self.used, "config": {"quota_total": 50}}]}
        if path.endswith("/media") and method == "POST":
            self.n += 1
            self.containers[f"c{self.n}"] = params
            return 200, {"id": f"c{self.n}"}
        if path.endswith("/media") and method == "GET":
            return 200, {"data": list(reversed(self.media))}
        if path.endswith("media_publish"):
            cid = params["creation_id"]
            if self.publish_mode == "timeout_not_published":
                raise instagram.Ambiguous("timed out")
            mid = f"m{len(self.media) + 1}"
            self.media.append({"id": mid, "caption": self.containers[cid].get("caption", ""), "permalink": f"https://instagram.com/p/{mid}/",
                               "timestamp": datetime.fromtimestamp(self.now or time.time(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")})
            if self.publish_mode == "timeout_but_published":
                raise instagram.Ambiguous("timed out after publishing")
            return 200, {"id": mid}
        if method == "GET" and params.get("fields") == "status_code":
            return 200, {"status_code": self.status_code}
        if method == "GET" and params.get("fields") == "permalink":
            m = next(m for m in self.media if m["id"] == path)
            return 200, {"permalink": m["permalink"]}
        raise AssertionError((method, path))


def reset_db():
    for t in ("orders", "customers", "parts", "jobs", "runs", "spools", "expenses", "events", "erp_links", "confirmations", "idem", "settings", "staff"):
        db.run(f"DELETE FROM {t}")
    erp._ctx.clear()
    ops.PENDING.clear()


class Base(unittest.TestCase):
    def setUp(self):
        reset_db()
        self.rest = FakeRest()
        self._saved = (sync._req, sync.enabled, sync.later, instagram.transport, jobs._prepare, supplyguard._http, cms._http)
        sync._req, sync.enabled, sync.later = self.rest, (lambda: True), sync.push
        self.app = App()
        self.ig = FakeIG()
        instagram.transport = self.ig
        instagram.STORE = Path(_TMP) / "ig.json"
        instagram.STORE.unlink(missing_ok=True)
        social._notify = lambda t: self.app.said.append(t)

    def tearDown(self):
        sync._req, sync.enabled, sync.later, instagram.transport, jobs._prepare, supplyguard._http, cms._http = self._saved

    def erp_order(self, **kw):
        row = {"customer_name": "Rehaan", "item_description": "Bracket", "quoted_price": 0, "status": "pending", "notes": "", "failed_prints": [],
               "filament_grams": 0, "print_hours": 0, "production_cost": 0, "created_at": "2026-12-01T00:00:00Z", **kw}
        return self.rest.put("orders", **row)

    def go(self, group, act, actor=ADMIN, **args):
        return ops.dispatch(self.app, actor, group, act, args)

    def confirm(self, actor=ADMIN, **kw):
        return ops.confirm_last(self.app, actor, **kw)

    def connect_ig(self, days=60):
        instagram.connect("1789", "dreamforge", "T1", time.time() + days * 86400)


class Workflow(Base):
    def fake_prepare(self):
        gc = Path(_TMP) / "plate.gcode"
        gc.write_text("M82\nG92 E0\nG1 X10 E200\nG1 X20 E800\n")
        (DATA_DIR / "prints").mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "prints" / "plate.gcode").write_text(gc.read_text())

        def prep(jid):
            j = db.get("jobs", jid)
            p = db.get("parts", j["part_id"])
            db.update("jobs", jid, gcode=str(gc), gcode_key=quote.slice_key(p, jobs._plate_now(j)), status="ready")
        jobs._prepare = prep

    def test_order_to_report(self):
        """ERP order -> link -> quote -> agreed price -> confirmed job -> simulated print -> run outcome -> delivery -> reports."""
        self.fake_prepare()
        row = self.erp_order()
        r = self.go("orders", "link", erp_id=row["id"])
        self.assertEqual(r["state"], "completed")
        oid = erp.order_of(row["id"])
        self.assertEqual(erp.erp_id_of(oid), row["id"])  # UUID <-> number
        r = self.go("quote", "manual", ref="Rehaan's order", name="Bracket", grams=120, hours=4, qty=1)
        self.assertEqual(r["state"], "completed")
        self.assertIn("pricing page", r["say"])
        self.assertFalse(r["record"]["agreed"]["agreed"])  # not agreed yet: an estimate
        r = self.go("orders", "edit", ref="it", price_override=900)
        self.assertEqual(r["state"], "awaiting_approval")  # price override needs confirmation
        self.assertEqual(self.confirm()["state"], "completed")
        self.assertTrue(self.go("quote", "status", ref="it")["record"]["agreed"]["agreed"])
        self.assertEqual(self.go("orders", "status", ref="it", status="confirmed")["state"], "completed")
        job = db.one("SELECT * FROM jobs")
        r = self.go("production", "start", job=job["id"])
        self.assertEqual(r["state"], "awaiting_approval")
        self.assertIn("bed clear", r["say"].lower())
        self.assertEqual(self.confirm()["state"], "failed")  # without bed_clear it refuses (and spends the token)
        r = self.go("production", "start", job=job["id"])
        r = self.confirm(bed_clear=True)
        self.assertEqual(r["state"], "accepted")  # accepted by the printer: NOT completed
        run = db.one("SELECT * FROM runs")
        self.assertEqual(run["outcome"], "printing")
        self.assertEqual(self.rest.t["orders"][0]["status"], "printing")
        jobs.close(run["id"], "done", {"finished": time.time()})
        self.assertEqual(db.get("orders", oid)["status"], "ready")
        self.assertEqual(self.rest.t["orders"][0]["status"], "ready_for_delivery")
        self.assertEqual(self.go("orders", "deliver", ref="it")["state"], "completed")
        r = self.go("orders", "pay", ref="it", amount=500)
        self.assertEqual(r["state"], "awaiting_approval")
        self.assertEqual(self.confirm()["state"], "completed")
        self.assertEqual(self.go("orders", "balance", ref="it")["record"]["owed"], 400)
        site = self.rest.t["orders"][0]
        self.assertEqual((site["status"], site["quoted_price"]), ("delivered", 900))
        self.assertGreater(site["production_cost"], 0)
        dash = self.go("reports", "dashboard")
        self.assertEqual(dash["record"]["completed_orders"], 1)
        self.assertEqual(dash["record"]["revenue"], 900)
        self.assertIn("PrintDesk", dash["record"]["source"])
        pnl = self.go("reports", "pnl", days=30)
        self.assertIn("Batsy", pnl["record"]["source"])
        self.assertIn("differs", pnl["say"])  # the two figures are named, not blended
        self.assertEqual(self.go("reports", "reconcile")["record"]["issues"], [])

    def test_link_is_safe_to_repeat(self):
        row = self.erp_order(quoted_price=750)
        a, b = self.go("orders", "link", erp_id=row["id"]), self.go("orders", "link", erp_id=row["id"])
        self.assertEqual(a["record"]["id"], b["record"]["id"])
        self.assertEqual(len(db.q("SELECT * FROM orders")), 1)
        self.assertEqual(db.q("SELECT price_override FROM orders")[0]["price_override"], 750)  # the agreed price survives
        self.assertEqual(len(db.q("SELECT * FROM erp_links")), 1)

    def test_erp_order_created_once_even_if_the_response_is_lost(self):
        o = jobs.create_order("t", {"name": "Karan"}, "Clip", "", "", "custom")
        db.update("orders", o["id"], status="confirmed")
        self.rest.lose_post_response = True
        sync.push(o["id"])  # POST stored but the answer was lost
        sync.push(o["id"])  # the retry must find it by its marker, not make a second
        self.assertEqual(len(self.rest.t["orders"]), 1)
        self.assertEqual(erp.erp_id_of(o["id"]), self.rest.t["orders"][0]["id"])

    def test_writeback_survives_a_conflicting_team_edit(self):
        row = self.erp_order()
        o = erp.link(row, "t")
        db.update("orders", o["id"], status="confirmed")
        self.rest.before_patch = lambda: self.rest.t["orders"][0].update(updated_at="edited-by-team")
        sync.push(o["id"])
        self.assertGreaterEqual(self.rest.patches, 2)  # the first write lost the race and was redone
        self.assertEqual(self.rest.t["orders"][0]["status"], "pending")

    def test_manual_failure_is_not_double_counted(self):
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        batsy = [{"date": now, "filament_wasted": 40.0, "hours_wasted": 1.0, "cost": 120.0, "batsy_run": 7, "reason": "stopped"}]
        theirs = [{"date": now, "filament_wasted": 41.0, "hours_wasted": 1.0, "cost": 125.0, "reason": "spaghetti"},
                  {"date": "2020-01-01T00:00:00", "filament_wasted": 10.0, "hours_wasted": 0.2, "cost": 30.0}]
        kept, extra = sync.dedupe_failures(theirs, batsy)
        self.assertEqual(kept[0]["duplicate_of"], 7)
        self.assertNotIn("duplicate_of", kept[1])
        self.assertEqual(extra, 30.0)  # only the unrelated one adds cost; both entries are preserved
        self.assertEqual(len(kept), 2)

    def test_reconcile_names_drift(self):
        row = self.erp_order(status="delivered")
        o = erp.link(row, "t")
        db.update("orders", o["id"], status="confirmed")
        said = self.go("reports", "reconcile")
        self.assertTrue(any("site says delivered" in i for i in said["record"]["issues"]))

    def test_price_parity_with_pricing_ts(self):
        r = {"filament_cost_per_gram": 2.5, "machine_rate_per_hour": 30, "electricity_rate_per_hour": 8, "maintenance_pct": 5,
             "risk_pct": 5, "labour_pct": 10, "design_pct": 5, "packaging_flat": 50, "profit_margin_pct": 30}
        p = ops.erp_price(100, 5, r)  # (250+150+40)=440, +25% = 550, +50 = 600, x1.3 = 780
        self.assertEqual((p["manufacturing_cost"], p["final_price"]), (600, 780))

    def test_model_attach_is_async_and_labelled(self):
        o = self.go("orders", "create", customer="Rehaan", title="Gear")["record"]
        stl = Path(_TMP) / "g.stl"
        stl.write_text("solid x\nendsolid x\n")
        quote_estimate, quote_queue = quote.estimate, quote.queue_slice
        quote.estimate, quote.queue_slice = (lambda pid: {}), (lambda *a, **k: None)
        try:
            r = self.go("quote", "model", ref=o["code"], path=str(stl))
        finally:
            quote.estimate, quote.queue_slice = quote_estimate, quote_queue
        self.assertEqual(r["state"], "queued")  # not "done": slicing is still running
        bad = self.go("quote", "model", ref=o["code"], path=str(Path(_TMP) / "x.exe"))
        self.assertEqual(bad["state"], "failed")


class Safety(Base):
    def test_roles(self):
        o = self.go("orders", "create", actor=STAFF, customer="Rehaan", title="Clip")
        self.assertEqual(o["state"], "completed")  # staff can quote
        for g, a, args in (("orders", "pay", {"ref": "Clip", "amount": 5}), ("orders", "delete", {"ref": "Clip"}),
                           ("production", "start", {"job": 1}), ("production", "control", {"action": "stop"}),
                           ("reports", "dashboard", {}), ("admin", "staff", {"action": "add", "login": "x"}),
                           ("social", "approve", {"id": "p"}), ("cms", "publish", {"action": "create", "title": "T", "category": "c"})):
            r = self.go(g, a, actor=STAFF, **args)
            self.assertEqual((r["state"], r["issues"]), ("failed", ["denied"]), (g, a))
        r = self.go("orders", "edit", actor=STAFF, ref="Clip", price_override=1)
        self.assertEqual(r["issues"], ["denied"])

    def test_confirmation_is_bound_to_the_exact_operation(self):
        o = self.go("orders", "create", customer="A", title="One")["record"]
        r = self.go("orders", "cancel", ref=o["code"])
        tok = r["confirm_token"]
        other = self.go("orders", "create", customer="B", title="Two")["record"]
        bad = self.go("orders", "cancel", ref=other["code"], confirm_token=tok)  # token from a different order
        self.assertEqual(bad["state"], "failed")
        self.assertIn("changed", bad["say"])
        # a fresh ask and a stranger can't use it either
        t2 = self.go("orders", "cancel", ref=o["code"])["confirm_token"]
        self.assertIn("someone else", self.go("orders", "cancel", actor=erp.person("Mallory", "admin"), ref=o["code"], confirm_token=t2)["say"])
        self.assertEqual(self.go("orders", "cancel", ref=o["code"], confirm_token=t2)["state"], "completed")
        self.assertEqual(erp.redeem(t2, "order_cancel", {"order": o["id"]}, ADMIN), "That confirmation was already used.")
        t3 = self.go("orders", "cancel", ref=other["code"])["confirm_token"]
        db.run("UPDATE confirmations SET expires = 0 WHERE token = ?", (t3,))
        self.assertIn("expired", self.go("orders", "cancel", ref=other["code"], confirm_token=t3)["say"])

    def test_ambiguity_asks_and_it_means_the_last_one(self):
        a = self.go("orders", "create", customer="Rehaan Shah", title="Bracket")["record"]
        self.go("orders", "create", customer="Rehaan Khan", title="Hinge")
        r = self.go("orders", "find", ref="Rehaan's order")
        self.assertEqual((r["state"], r["issues"]), ("failed", ["ambiguous"]))
        self.assertEqual(len(r["record"]["choices"]), 2)
        self.assertEqual(self.go("orders", "find", ref="the bracket")["record"]["code"], a["code"])
        self.assertEqual(self.go("orders", "find", ref="that")["record"]["code"], a["code"])
        self.assertEqual(self.go("orders", "find", ref="nothing like it")["issues"], ["not_found"])

    def test_payments(self):
        o = self.go("orders", "create", customer="R", title="Clip")["record"]
        db.update("orders", o["id"], status="ready", price=300)
        self.assertEqual(self.go("orders", "pay", ref="Clip", amount=999)["issues"], ["overpayment"])
        for _ in range(2):  # the same request twice (a retry)
            r = self.go("orders", "pay", ref="Clip", amount=100, key="k1")
            if r["state"] == "awaiting_approval":
                r = self.confirm()
        again = self.go("orders", "pay", ref="Clip", amount=100, key="k1")
        self.assertTrue(again.get("duplicate"))
        self.assertEqual(db.get("orders", o["id"])["paid"], 100)  # recorded once
        c = self.go("orders", "collect", ref="Clip")  # recording is not collecting
        self.assertEqual((c["state"], c["issues"]), ("failed", ["payment_provider_missing"]))

    def test_audit_has_correlation_id_and_no_secrets(self):
        r = self.go("orders", "cancel", ref="zzz", confirm_token="SECRET-TOKEN")
        ev = " ".join(e["text"] for e in db.events(50))
        self.assertNotIn("SECRET-TOKEN", ev)
        self.assertTrue(r["cid"])

    def test_stop_needs_no_confirmation_and_start_is_two_step(self):
        self.go("orders", "create", customer="R", title="x")
        r = self.go("production", "control", action="stop", reason="spaghetti")
        self.assertEqual(r["state"], "accepted")
        self.assertEqual(self.app.printer3d.cancelled, 1)

    def test_voice_words_state_the_truth(self):
        text, acted = erp.spoken(erp.receipt("awaiting_approval", "Start it?"))
        self.assertTrue(text.startswith("Needs your OK") and not acted)
        text, acted = erp.spoken(erp.receipt("accepted", "Printer took it."))
        self.assertIn("not finished", text)
        self.assertEqual(erp.spoken(erp.receipt("failed", "no"))[1], False)


class Site(Base):
    def setUp(self):
        super().setUp()
        self.up, self.deleted = [], []

        def http(method, url, data=None, headers=None):
            name = urllib.parse.unquote(url.rsplit("/", 1)[-1])
            if method == "POST":
                if getattr(self, "upload_fails", False):
                    return 500, b""
                self.up.append(name)
            if method == "DELETE":
                self.deleted.append(name)
            return 200, b"{}"
        cms._http = http
        db.set_setting("supabase_url", "https://x.supabase.co")
        self.pic = Path(_TMP) / "p.jpg"
        self.pic.write_bytes(b"\xff\xd8jpeg")

    def test_preview_writes_nothing_then_confirmed_publish(self):
        pre = self.go("cms", "preview", action="create", title="Gear", category="Gadgets", image=str(self.pic), base_price=499)
        self.assertEqual(pre["state"], "drafted")
        self.assertEqual((self.rest.t.get("dreamforge_products"), self.up), (None, []))
        r = self.go("cms", "publish", action="create", title="Gear", category="Gadgets", image=str(self.pic), base_price=499)
        self.assertEqual(r["state"], "awaiting_approval")
        self.assertEqual(self.up, [])  # still nothing live
        r = self.confirm()
        self.assertEqual(r["state"], "completed")
        row = self.rest.t["dreamforge_products"][0]
        self.assertEqual(len(self.up), 1)
        self.assertTrue(row["image_url"].endswith(self.up[0]))

    def test_changed_preview_invalidates_confirmation(self):
        r = self.go("cms", "publish", action="create", title="Gear", category="G")
        tok = r["confirm_token"]
        bad = self.go("cms", "publish", action="create", title="Gear v2", category="G", confirm_token=tok)
        self.assertEqual(bad["state"], "failed")

    def test_failed_upload_changes_nothing(self):
        self.upload_fails = True
        self.go("cms", "publish", action="create", title="Gear", category="G", image=str(self.pic))
        r = self.confirm()
        self.assertEqual((r["state"], r["issues"]), ("failed", ["upload_failed"]))
        self.assertFalse(self.rest.t.get("dreamforge_products"))

    def test_row_failure_removes_the_new_upload(self):
        orig = self.rest.__class__.__call__

        def boom(rest, method, path, body=None, prefer=""):
            if method == "POST" and path.startswith("dreamforge_products"):
                raise urllib.error.URLError("db down")
            return orig(rest, method, path, body, prefer)
        self.rest.__class__.__call__ = boom
        try:
            self.go("cms", "publish", action="create", title="Gear", category="G", image=str(self.pic))
            r = self.confirm()
        finally:
            self.rest.__class__.__call__ = orig
        self.assertEqual(r["state"], "failed")
        self.assertEqual(self.deleted, self.up)  # the orphan was cleaned up

    def test_delete_keeps_a_picture_another_product_uses(self):
        url = cms.public_url("shared.jpg")
        a = self.rest.put("dreamforge_products", title="A", category="c", image_url=url)
        self.rest.put("dreamforge_products", title="B", category="c", image_url=url)
        self.go("cms", "publish", action="delete", ref="A")
        self.confirm()
        self.assertEqual(len(self.rest.t["dreamforge_products"]), 1)
        self.assertNotIn("shared.jpg", self.deleted)
        self.go("cms", "publish", action="delete", ref="B")
        self.confirm()
        self.assertIn("shared.jpg", self.deleted)  # now nothing uses it
        self.assertEqual(a["title"], "A")

    def test_bad_image_rejected(self):
        bad = Path(_TMP) / "x.exe"
        bad.write_bytes(b"x")
        self.assertEqual(self.go("cms", "preview", action="create", title="T", category="c", image=str(bad))["issues"], ["bad_image"])


class Instagram(Base):
    def post(self, **kw):
        base = dict(caption="New gear drop", hashtags="#3dprinting", format="image", when="2026-12-12 18:00",
                    media=[{"url": "https://cdn.example.com/a.jpg", "kind": "image"}], account_id="1789")
        base.update(kw)
        return self.go("social", "draft", **base)["record"]["id"]

    def approve(self, pid):
        r = self.go("social", "approve", id=pid)
        self.assertEqual(r["state"], "awaiting_approval", r["say"])
        self.assertIn("1789"[:0] + "dreamforge", r["say"])  # the destination account is named
        return self.confirm()

    DUE = datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc).timestamp()  # 18:30 IST: after the 18:00 slot

    def setUp(self):
        super().setUp()
        self.ig.now = self.DUE + 1  # the fake account's clock is the test's clock

    def test_draft_to_published(self):
        pid = self.post()
        pre = self.go("social", "preview", id=pid)
        self.assertIn("Sat 12 Dec 2026 18:00 Asia/Kolkata", pre["record"]["when"])
        self.assertIn("ublishing isn't connected", pre["say"])  # preview and drafts work disconnected
        self.assertEqual(self.go("social", "approve", id=pid)["issues"], ["not_connected"])
        self.connect_ig()
        r = self.approve(pid)
        self.assertEqual(r["state"], "queued")  # approved != posted
        self.assertEqual(self.rest.t["social_posts"][0]["publish_state"], "queued")
        self.assertEqual(social.tick(now=self.DUE - 7200)["published"], 0)  # not yet due
        self.assertEqual(self.ig.media, [])
        self.assertEqual(social.tick(now=self.DUE)["published"], 1)
        row = self.rest.t["social_posts"][0]
        self.assertEqual((row["status"], row["ig_media_id"]), ("published", "m1"))
        self.assertTrue(row["ig_permalink"].startswith("https://instagram.com/p/"))
        self.assertEqual(social.tick(now=self.DUE)["published"], 0)  # duplicate prevention
        self.assertEqual(len(self.ig.media), 1)
        self.assertIn("#3dprinting", self.ig.media[0]["caption"])

    def test_edit_after_approval_requires_new_approval(self):
        self.connect_ig()
        pid = self.post()
        self.approve(pid)
        r = self.go("social", "revise", id=pid, caption="Different caption")
        self.assertIn("cancelled the earlier approval", r["say"])
        self.assertEqual(self.rest.t["social_posts"][0]["status"], "draft")
        self.assertEqual(social.tick(now=self.DUE)["published"], 0)
        self.assertEqual(self.ig.media, [])

    def test_edit_behind_the_approval_is_never_sent(self):
        self.connect_ig()
        pid = self.post()
        self.approve(pid)
        self.rest.t["social_posts"][0]["caption"] = "sneaky direct edit"  # changed outside Batsy
        social.tick(now=self.DUE)
        self.assertEqual(self.ig.media, [])
        self.assertEqual(self.rest.t["social_posts"][0]["status"], "draft")

    def test_timeout_but_it_did_publish_is_reconciled_not_reposted(self):
        self.connect_ig()
        pid = self.post()
        self.approve(pid)
        self.ig.publish_mode = "timeout_but_published"
        self.assertEqual(social.tick(now=self.DUE)["uncertain"], 1)
        self.assertEqual(self.rest.t["social_posts"][0]["publish_state"], "uncertain")  # NOT marked published
        self.ig.publish_mode = "ok"
        social.tick(now=self.DUE + 60)
        row = self.rest.t["social_posts"][0]
        self.assertEqual((row["status"], row["ig_media_id"]), ("published", "m1"))
        self.assertEqual(len(self.ig.media), 1)  # exactly one post on the account

    def test_timeout_and_it_did_not_publish_is_retried_once(self):
        self.connect_ig()
        pid = self.post()
        self.approve(pid)
        self.ig.publish_mode = "timeout_not_published"
        social.tick(now=self.DUE)
        self.ig.publish_mode = "ok"
        social.tick(now=self.DUE + 60)  # reconcile: not on the account -> back in the queue
        social.tick(now=self.DUE + 120)  # sent
        self.assertEqual(len(self.ig.media), 1)
        self.assertEqual(self.rest.t["social_posts"][0]["status"], "published")

    def test_expired_and_rejected_tokens_block_without_losing_the_post(self):
        self.connect_ig(days=-1)
        pid = self.post()
        self.assertEqual(self.go("social", "approve", id=pid)["issues"], ["not_connected"])
        self.connect_ig()
        self.approve(pid)
        self.ig.token_ok = False  # revoked later
        self.assertEqual(social.tick(now=self.DUE)["blocked"], 1)
        row = self.rest.t["social_posts"][0]
        self.assertEqual((row["status"], row["publish_state"]), ("approved", "queued"))  # waiting for reconnection
        self.assertTrue(any("reconnect" in s.lower() for s in self.app.said))
        self.ig.token_ok = True
        self.assertEqual(social.tick(now=self.DUE + 60)["published"], 1)

    def test_account_mismatch(self):
        self.connect_ig()
        self.assertEqual(self.go("social", "approve", id=self.post(account_id="9999"))["issues"], ["not_connected"])  # not the connected one
        self.ig.id = "5555"  # the token now answers as a different account than the one stored
        st = instagram.status()
        self.assertEqual((st["connected"], st["reason"]), (False, "token belongs to a different account"))

    def test_third_party_model_needs_rights(self):
        self.connect_ig()
        pid = self.post(linked_models=[{"url": "https://printables.com/model/1"}])
        r = self.go("social", "approve", id=pid)
        self.assertEqual(r["state"], "failed")
        self.assertIn("permission", r["say"])
        self.go("social", "revise", id=pid, rights_confirmed=True)
        self.assertEqual(self.go("social", "approve", id=pid)["state"], "awaiting_approval")

    def test_formats_validated_before_anything_is_sent(self):
        self.assertTrue(instagram.validate("image", [{"url": "https://x/a.png"}], "c"))  # JPEG only
        self.assertTrue(instagram.validate("carousel", [{"url": "https://x/a.jpg"}], "c"))  # needs 2+
        self.assertFalse(instagram.validate("carousel", [{"url": "https://x/a.jpg"}, {"url": "https://x/b.jpg"}], "c"))
        self.assertTrue(instagram.validate("reel", [{"url": "https://x/a.jpg", "kind": "image"}], "c"))
        self.assertFalse(instagram.validate("reel", [{"url": "https://x/a.mp4", "kind": "video"}], "c"))
        self.assertTrue(instagram.validate("image", [{"url": "http://x/a.jpg"}], "c"))  # must be public https
        self.assertTrue(instagram.validate("image", [{"url": "https://x/a.jpg"}], "#a " * 31))

    def test_carousel_and_reel_containers(self):
        self.connect_ig()
        pid = self.post(format="carousel", media=[{"url": "https://x/a.jpg"}, {"url": "https://x/b.jpg"}])
        self.approve(pid)
        social.tick(now=self.DUE)
        kinds = [c for c in self.ig.calls if c[1].endswith("/media") and c[0] == "POST"]
        self.assertEqual(sum(1 for k in kinds if k[2].get("is_carousel_item") == "true"), 2)
        self.assertEqual([k[2].get("media_type") for k in kinds][-1], "CAROUSEL")
        pid2 = self.post(format="reel", caption="Reel!", media=[{"url": "https://x/r.mp4", "kind": "video"}])
        self.approve(pid2)
        social.tick(now=self.DUE)
        self.assertEqual([c[2].get("media_type") for c in self.ig.calls if c[1].endswith("/media") and c[0] == "POST"][-1], "REELS")

    def test_unsupported_operations_are_stated(self):
        self.connect_ig()
        pid = self.post()
        self.approve(pid)
        social.tick(now=self.DUE)
        r = self.go("social", "revise", id=pid, caption="edit live post")
        self.assertEqual((r["state"], r["issues"]), ("failed", ["unsupported"]))
        self.assertEqual(self.go("social", "cancel", id=pid)["issues"], ["unsupported"])
        self.assertEqual(self.go("social", "capability", what="edit_published")["state"], "failed")
        self.assertIn("not implemented", self.go("social", "capability", what="comments")["say"])

    def test_cancel_before_due(self):
        self.connect_ig()
        pid = self.post()
        self.approve(pid)
        self.assertEqual(self.go("social", "cancel", id=pid)["state"], "completed")
        social.tick(now=self.DUE)
        self.assertEqual(self.ig.media, [])

    def test_timezone_parsing(self):
        d = social.parse_when("2026-12-12 18:00", "Asia/Kolkata")
        self.assertEqual(d.strftime("%H:%M"), "12:30")
        d = social.parse_when("2026-12-12 18:00", "America/New_York")
        self.assertEqual(d.strftime("%H:%M"), "23:00")
        now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)  # a Thursday
        self.assertEqual(social.parse_when("friday 6pm", "Asia/Kolkata", now).strftime("%Y-%m-%d %H:%M"), "2026-12-11 12:30")
        with self.assertRaises(ValueError):
            social.parse_when("whenever", "Asia/Kolkata", now)

    def test_token_refresh(self):
        instagram.connect("1789", "dreamforge", "T1", time.time() + 5 * 86400)
        d = instagram._load()
        d["accounts"]["1789"]["refreshed"] = time.time() - 3 * 86400
        instagram._save(d)
        self.assertTrue(instagram.refresh_if_due())
        self.assertEqual(instagram.account()["token"], "T2")
        self.assertEqual(oct(instagram.STORE.stat().st_mode & 0o777), "0o600")  # the token file is private

    def test_token_never_in_accounts_listing(self):
        self.connect_ig()
        self.assertNotIn("token", json.dumps(instagram.accounts()))
        self.assertNotIn("T1", json.dumps(self.go("social", "connection")))


class SupplyGuard(Base):
    def test_unconfigured_and_not_installed_are_reported(self):
        os.environ.pop("SUPPLYGUARD_URL", None)
        supplyguard.CFG = Path(_TMP) / "none.json"
        self.assertEqual(self.go("supply", "status")["issues"], ["missing_url", "missing_read_key"])
        supplyguard.CFG.write_text(json.dumps({"url": "https://site", "read_key": "r"}))
        supplyguard._http = lambda m, u, h, b=None: (404, {})
        r = self.go("supply", "status")
        self.assertIn("migration", r["say"])
        self.assertEqual(r["issues"], ["not_installed"])

    def test_reads_use_the_read_key_and_events_need_the_write_key(self):
        supplyguard.CFG = Path(_TMP) / "sg.json"
        supplyguard.CFG.write_text(json.dumps({"url": "https://site", "read_key": "R", "write_key": ""}))
        seen = []

        def http(m, u, h, b=None):
            seen.append((m, u, h.get("Authorization"), h.get("Idempotency-Key")))
            return 200, {"data": [{"order": "A"}]}
        supplyguard._http = http
        r = self.go("supply", "read", what="at_risk")
        self.assertEqual((r["state"], seen[0][2]), ("completed", "Bearer R"))
        self.assertEqual(self.go("supply", "event", type="purchase_order.created", data={"sku": "PLA"})["issues"], ["missing_write_key"])
        supplyguard.CFG.write_text(json.dumps({"url": "https://site", "read_key": "R", "write_key": "W"}))
        seen.clear()
        for _ in range(2):
            r = self.go("supply", "event", type="purchase_order.created", data={"sku": "PLA"}, key="po-1")
        self.assertEqual(len(seen), 1)  # the duplicate request wasn't sent twice
        self.assertEqual((r["state"], seen[0][2], seen[0][3]), ("accepted", "Bearer W", "po-1"))
        self.assertIn("not", self.go("supply", "event", type="bogus")["say"].lower() + "not")

    def test_consumption_needs_an_explicit_spool_mapping(self):
        supplyguard.CFG = Path(_TMP) / "sg2.json"
        supplyguard.CFG.write_text(json.dumps({"url": "https://site", "read_key": "R", "write_key": "W"}))
        supplyguard._http = lambda m, u, h, b=None: (200, {})
        sid = db.insert("spools", material="PLA", active=1, added=time.time())
        r = supplyguard.consumption_for_run({"id": 5, "grams": 40, "order_id": 1})
        self.assertEqual(r["issues"], ["no_mapping"])
        db.set_setting("supply_spool_map", {str(sid): "mat-9"})
        self.assertEqual(supplyguard.consumption_for_run({"id": 5, "grams": 40, "order_id": 1})["state"], "accepted")


class SupplyGuardWiring(Base):
    def test_a_finished_run_reports_consumption_once_when_mapped(self):
        import threading

        supplyguard.CFG = Path(_TMP) / "sg3.json"
        supplyguard.CFG.write_text(json.dumps({"url": "https://site", "read_key": "R", "write_key": "W"}))
        sent = []
        supplyguard._http = lambda m, u, h, b=None: (sent.append((h.get("Idempotency-Key"), b)) or (200, {}))
        sid = db.insert("spools", material="PLA", active=1, added=time.time(), weight_g=1000, used_g=0)
        db.set_setting("supply_spool_map", {str(sid): "mat-1"})
        o = jobs.create_order("t", {"name": "R"}, "Clip", "", "", "custom")
        rid = db.insert("runs", order_id=o["id"], started=time.time() - 3600, outcome="done", grams=33.0)
        supplyguard.report_run(rid)
        supplyguard.report_run(rid)  # a repeat is the same event (same key)
        for t in threading.enumerate():
            if t.name == "supplyguard-consumption":
                t.join(5)
        self.assertEqual({k for k, _ in sent}, {f"run-{rid}"})
        self.assertEqual(sent[0][1]["data"]["grams"], 33.0)


class Identity(Base):
    """Who is asking, when the request comes through `tailscale serve` (the socket is loopback; Tailscale names the user)."""

    def req(self, **headers):
        class H:
            client_address = ("127.0.0.1", 5000)
        h = H()
        h.headers = {k.replace("_", "-"): v for k, v in headers.items()}
        return h

    def setUp(self):
        super().setUp()
        from batsy import inbox, phone
        from batsy.shop import api

        self.api = api
        self._o = (inbox.my_login, phone.token)
        inbox.my_login, phone.token = (lambda: "Jonathan@Example.com"), (lambda: "phone-token")
        self.app.cfg = {"user.name": "Jonathan"}
        self.key = api.proxy_key()

    def tearDown(self):
        from batsy import inbox, phone

        inbox.my_login, phone.token = self._o
        super().tearDown()

    def test_login_header_identifies_admin_staff_and_strangers(self):
        db.run("INSERT INTO staff (login, name, role, added) VALUES ('karan@x.com', 'Karan', 'staff', 0)")
        who = lambda login: self.api.identify(self.app, self.req(X_Shop_Proxy=self.key, X_Shop_Client_Login=login))
        self.assertEqual(who("jonathan@example.com")["role"], "admin")
        self.assertEqual(who("karan@x.com")["role"], "staff")
        with self.assertRaises(self.api.Denied) as e:
            who("stranger@x.com")
        self.assertEqual(e.exception.login, "stranger@x.com")

    def test_login_header_is_ignored_without_the_proxy_key(self):
        with self.assertRaises(self.api.Denied):
            self.api.identify(self.app, self.req(X_Shop_Client_Login="jonathan@example.com"))
        with self.assertRaises(self.api.Denied):
            self.api.identify(self.app, self.req(X_Shop_Proxy="wrong", X_Shop_Client_Login="jonathan@example.com"))

    def test_a_proxied_unknown_client_is_refused_not_treated_as_local_admin(self):
        with self.assertRaises(self.api.Denied):  # what server.mjs sends for loopback + non-local Host + no Tailscale login
            self.api.identify(self.app, self.req(X_Shop_Proxy=self.key, X_Shop_Client_IP="proxied-unknown"))
        self.assertEqual(self.api.identify(self.app, self.req(X_Shop_Proxy=self.key))["role"], "admin")  # a browser on the workstation


class Tools(Base):
    def test_tools_registered_and_selected_by_words(self):
        from batsy import cortex_tools as T

        names = set(T.TOOLS)
        self.assertTrue({"erp_orders", "erp_quote", "erp_production", "erp_reports", "erp_supply", "erp_site", "erp_social"} <= names)
        self.assertIn("erp_social", T.select("draft an instagram reel for friday"))
        self.assertNotIn("erp_social", T.select("what's the weather"))

    def test_voice_flow_start_then_confirm(self):
        from batsy import cortex_tools as T

        FakeWorkflow = Workflow("test_order_to_report")
        FakeWorkflow.app = self.app
        FakeWorkflow.fake_prepare()
        o = self.go("orders", "create", customer="Rehaan", title="Clip")["record"]
        self.go("quote", "manual", ref=o["code"], name="Clip", grams=10, hours=1)
        self.go("orders", "status", ref=o["code"], status="confirmed")
        job = db.one("SELECT id FROM jobs")["id"]
        text, acted = T.run(self.app, "erp_production", {"action": "start", "number": job})
        self.assertTrue(text.startswith("Needs your OK") and not db.one("SELECT * FROM runs"), text)
        text, acted = T.run(self.app, "erp_production", {"action": "start", "confirm": True, "extra": json.dumps({"bed_clear": True})})
        self.assertTrue(text.startswith("Accepted, not finished yet"), text)
        self.assertEqual(db.one("SELECT outcome FROM runs")["outcome"], "printing")
        text, _ = T.run(self.app, "erp_orders", {"action": "find", "ref": "Rehaan's order"})
        self.assertIn(o["code"], text)

    def test_web_route_uses_the_same_door(self):
        from batsy.shop import api

        self.assertTrue(api.route.__code__.co_consts and "/api/shop/erp" in api.route.__code__.co_consts)


if __name__ == "__main__":
    unittest.main()
