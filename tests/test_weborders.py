"""DreamForge website orders -> customer WhatsApp + Batsy's memory, against fakes (no Supabase, no WhatsApp).
Run:  python3 -m unittest tests.test_weborders -v"""
import os
import tempfile

os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="batsy-weborders-test-")
os.environ["DREAMFORGE_SITE_URL"] = "https://dreamforge.test/"

import unittest  # noqa: E402
import urllib.parse  # noqa: E402

from batsy.shop import db, jobs, leads, sync, weborders, whatsapp  # noqa: E402

SID = "3f2a9c10-1111-4222-8333-444455556666"


class Fake:
    def __init__(self):
        self.rows, self.sent, self.group = [], [], []

    def req(self, method, path, body=None, prefer=""):
        _, _, qs = path.partition("?")
        q = dict(urllib.parse.parse_qsl(qs))
        rows = self.rows
        if "id" in q:
            ids = q["id"][4:-1].split(",")
            rows = [r for r in rows if r["id"] in ids]
        if "created_at" in q:
            rows = [r for r in rows if r["created_at"] > q["created_at"][3:]]
        return [dict(r) for r in rows if r.get("order_mode") != "enquiry"]


class WebOrders(unittest.TestCase):
    def setUp(self):
        self.f = Fake()
        sync._req, sync.enabled = self.f.req, lambda: True
        whatsapp.send_to = lambda app, n, t: self.f.sent.append((n, t)) or True
        whatsapp.say = lambda app, t, **k: self.f.group.append(t) or True
        db.set_setting("weborders.since", "2026-12-19T00:00:00+00:00")

    def test_phone(self):  # what the website stores (+91 98765 43210) and older free-typed numbers -> one WhatsApp number
        for typed in ("+91 98765 43210", "9876543210", "98765-43210", "09876543210", "919876543210", "+91-98765-43210"):
            self.assertEqual(weborders.phone(typed), "919876543210", typed)
        self.assertEqual(weborders.phone(""), "")

    def test_flow(self):
        self.f.rows.append({"id": SID, "type": "website_order", "order_mode": "cart", "status": "pending",
                            "created_at": "2026-12-19T10:00:00+00:00", "customer_name": "Priya Raman",
                            "customer_phone": "98765 43210", "item_description": f"2 × Dragon (PLA, black) [{SID}]",
                            "quoted_price": 850, "notes": ""})
        self.f.rows.append({"id": "x", "type": "website_order", "order_mode": "enquiry", "created_at": "2026-12-19T11:00:00+00:00"})
        weborders.poll()
        self.assertEqual(len(self.f.sent), 1)
        n, t = self.f.sent[0]
        self.assertEqual(n, "919876543210")
        self.assertIn("https://dreamforge.test/order/" + SID, t)
        self.assertIn("#3F2A9C10", t)
        self.assertIn("2 × Dragon (PLA, black)", t)
        self.assertNotIn("[", t)
        weborders.poll()  # nothing new: no second greeting
        self.assertEqual(len(self.f.sent), 1)

        w = weborders.customer("+91 98765 43210")  # remembered: customer + Batsy order
        o = jobs.order(w["order_id"])
        self.assertEqual(o["customer"]["name"], "Priya Raman")
        self.assertEqual(o["external_id"], SID)
        self.assertIs(sync.link({"id": SID}, "x")["id"], o["id"])  # PrintDesk's Slice finds the same order

        self.f.rows[0]["status"] = "printing"  # "Start print" on the board
        weborders.poll()
        self.assertEqual(len(self.f.sent), 2)
        self.assertIn("is confirmed at ₹850", self.f.sent[1][1])
        self.assertFalse(weborders.confirmed(o["id"]))  # only once

        leads.heard = lambda app, n, t: ""
        r = whatsapp.handle(None, {"lead_reply": True, "from": "919876543210", "text": "when will it ship?"})
        self.assertEqual(r["customer"], "Priya Raman")
        self.assertIn("when will it ship?", self.f.group[-1])
        self.assertIn(o["code"], self.f.group[-1])
        r = whatsapp.handle(None, {"lead_reply": True, "from": "910000000000", "text": "hi"})
        self.assertEqual(r["customer"], "")


if __name__ == "__main__":
    unittest.main()
