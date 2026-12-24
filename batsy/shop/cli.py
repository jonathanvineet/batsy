"""`batsy shop ...`: the company from the terminal.

  batsy shop status                 today, the queue, the last 30 days
  batsy shop queue                  the queue in print order
  batsy shop ask "question"         the business brain (local model, Claude Code when it's hard)
  batsy shop key                    PrintDesk Pro's proxy key (its .env.local BATSY_SHOP_KEY)
  batsy shop staff add LOGIN NAME   let a tailnet login use PrintDesk (staff); `staff admin LOGIN NAME`; `staff rm LOGIN`
  batsy shop whatsapp add PHONE NAME [--admin] [--title "co-founder"]   who may talk to Batsy in the WhatsApp group; `whatsapp` lists, `rm PHONE`, `key`
  batsy shop supabase --env FILE    Supabase credentials for when PrintDesk's site isn't running (SUPABASE_URL +
                                    SUPABASE_SERVICE_ROLE_KEY from that .env and the .env.local beside it). While
                                    the site runs, Batsy goes through its cached database gateway instead.
  batsy shop import-supabase        old PrintDesk orders and price list, from Supabase (SUPABASE_URL and
                                    SUPABASE_SERVICE_ROLE_KEY in the environment, or --env path/to/.env)
"""
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from batsy.shop import api, brain, costing, db, jobs, quote, reports, sync


def _env(path: str | None) -> dict:
    """The environment, then FILE's .env.local sibling (where the secrets live), then FILE itself."""
    env = dict(os.environ)
    if path:
        p = Path(path).expanduser()
        files = [p.parent / ".env.local", p] if p.name == ".env" else [p]
        if p.name == ".env.local" and (p.parent / ".env").exists():
            files.append(p.parent / ".env")  # the URL is in the committed .env
        text = "\n".join(f.read_text() for f in files if f.exists())
        for line in text.splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return env


def import_supabase(env_path: str | None = None) -> str:
    env = _env(env_path)
    url = (env.get("SUPABASE_URL") or env.get("NEXT_PUBLIC_SUPABASE_URL") or "").rstrip("/")
    key = env.get("SUPABASE_SERVICE_ROLE_KEY") or ""
    if not url or not key:
        return "Need SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY."

    def get(table: str, extra: str = "") -> list:
        req = urllib.request.Request(f"{url}/rest/v1/{table}?select=*{extra}",
                                     headers={"apikey": key, "Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())

    def ts(s: str | None) -> float:
        if not s:
            return time.time()
        from datetime import datetime

        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()

    n = 0
    status = {"pending": "confirmed", "printing": "printing", "ready_for_delivery": "ready", "delivered": "delivered",
              "cancelled": "cancelled"}
    for o in get("orders", "&order=created_at.asc"):
        if db.one("SELECT id FROM orders WHERE external_id = ?", (o["id"],)):
            continue
        cust = {"name": o.get("customer_name") or "Unknown"}
        made = jobs.create_order("import", cust, o.get("item_description") or "", o.get("due_date") or "",
                                 o.get("notes") or "", o.get("type") or "custom")
        quote.add_manual_part(made["id"], o.get("item_description") or "Part", float(o.get("filament_grams") or 0),
                              float(o.get("print_hours") or 0))
        st = status.get(o.get("status"), "confirmed")
        price = float(o.get("quoted_price") or o.get("final_price") or 0)
        db.update("orders", made["id"], status=st, price=price, external_id=o["id"],
                  created=ts(o.get("created_at")), updated=ts(o.get("updated_at")),
                  delivered=ts(o.get("updated_at")) if st == "delivered" else None,
                  paid=price if st == "delivered" else 0)
        n += 1
    rates = get("pricing_rates", "&order=updated_at.desc&limit=1")
    if rates:
        costing.set_rates({k: v for k, v in rates[0].items() if k in costing.DEFAULT_RATES})
    return f"Imported {n} orders" + (" and the price list." if rates else ".")


def main(argv: list[str]) -> None:
    db.connect()
    cmd = argv[0] if argv else "status"
    if cmd == "status":
        print(reports.today_line())
        print(json.dumps(reports.pnl(30), indent=1))
    elif cmd == "queue":
        for j in jobs.queue_list():
            print(f"{j['id']:>4} {j['status']:<9} {j['order_code']} {j['part']} x{j['copies'] - j['done_copies']} "
                  f"{j['left_hours']} h{'  due ' + j['due'] if j.get('due') else ''}")
    elif cmd == "ask":
        r = brain.ask(" ".join(argv[1:]), "terminal", True)
        print(f"[{r['by']}] {r['answer']}")
        for a in r["actions"]:
            print("suggests:", json.dumps(a))
    elif cmd == "key":
        print(api.proxy_key())
    elif cmd == "staff" and len(argv) >= 3:
        if argv[1] in ("rm", "remove"):
            db.run("DELETE FROM staff WHERE login = ?", (argv[2].lower(),))
        else:
            role = "admin" if argv[1] == "admin" else "staff"
            db.run("INSERT INTO staff (login, name, role, added) VALUES (?, ?, ?, ?) ON CONFLICT(login) DO UPDATE SET "
                   "name = excluded.name, role = excluded.role",
                   (argv[2].lower(), " ".join(argv[3:]) or argv[2], role, time.time()))
        print(json.dumps(db.q("SELECT * FROM staff"), indent=1))
    elif cmd == "supabase":
        env = _env(argv[argv.index("--env") + 1] if "--env" in argv else None)
        url = env.get("SUPABASE_URL") or env.get("NEXT_PUBLIC_SUPABASE_URL") or ""
        key = env.get("SUPABASE_SERVICE_ROLE_KEY") or ""
        if not url or not key:
            print("Need SUPABASE_URL (or NEXT_PUBLIC_SUPABASE_URL) and SUPABASE_SERVICE_ROLE_KEY.")
            sys.exit(1)
        sync.set_creds(url, key)
        sync.pull_rates(force=True)
        print("Linked to the site. Price list:", json.dumps({k: v for k, v in costing.rates().items() if k != "materials"}))
    elif cmd == "erp" and len(argv) >= 3:  # batsy shop erp <group> <action> ['{"json": "args"}']
        from batsy.shop import erp, ops

        r = ops.dispatch(None, erp.person(), argv[1], argv[2], json.loads(argv[3]) if len(argv) > 3 else {})
        print(erp.spoken(r)[0])
        print(json.dumps(r.get("record"), indent=1, default=str)[:3000])
    elif cmd == "reconcile":
        from batsy.shop import erp, ops

        r = ops.dispatch(None, erp.person(), "reports", "reconcile", {})
        print(r["say"])
        for i in r["record"]["issues"]:
            print(" -", i)
    elif cmd == "instagram":
        from batsy.shop import instagram, social

        sub = argv[1] if len(argv) > 1 else "status"
        env = os.environ
        if sub == "status":
            print(json.dumps(instagram.status(), indent=1))
        elif sub == "login-url":
            print(instagram.login_url(env["INSTAGRAM_APP_ID"], env["INSTAGRAM_REDIRECT"], "batsy"))
        elif sub == "code":  # the code Instagram redirected back with; the app secret comes from the environment only
            print(instagram.exchange_code(env["INSTAGRAM_APP_ID"], env["INSTAGRAM_APP_SECRET"], env["INSTAGRAM_REDIRECT"], argv[2]))
        elif sub == "token":  # a long-lived token you already have: from INSTAGRAM_TOKEN (never from the command line)
            if env["INSTAGRAM_TOKEN"].startswith("EAA"):  # Facebook login: through the linked Page
                if env.get("INSTAGRAM_ID"):  # the account id is given: no Page lookup (the login config offers no Page permissions)
                    ig = instagram._call("GET", env["INSTAGRAM_ID"], env["INSTAGRAM_TOKEN"], {"fields": "username"})
                    fa = {"id": env["INSTAGRAM_ID"], "username": ig.get("username", ""), "token": env["INSTAGRAM_TOKEN"], "page_id": "", "page": "(none)"}
                else:
                    fa = instagram.facebook_account(env["INSTAGRAM_TOKEN"])
                instagram.connect(fa["id"], fa["username"], fa["token"], time.time() + 60 * 86400)
                st = instagram._load()
                st["accounts"][fa["id"]]["page_id"] = fa["page_id"]
                instagram._save(st)
                print("Connected as", fa["username"], "through the Page", fa["page"])
            else:
                me = instagram._call("GET", "me", env["INSTAGRAM_TOKEN"], {"fields": "user_id,username"})
                instagram.connect(str(me["user_id"]), me.get("username", ""), env["INSTAGRAM_TOKEN"], time.time() + 60 * 86400)
                print("Connected as", me.get("username"))
        elif sub == "tick":
            print(social.tick())
        else:
            print("instagram status | login-url | code CODE | token | tick")
    elif cmd == "supply":
        from batsy.shop import erp, supplyguard

        print(erp.spoken(supplyguard.status())[0])
    elif cmd == "whatsapp":  # batsy shop whatsapp [list | add PHONE NAME [--admin] | rm PHONE | key]
        from batsy.shop import whatsapp

        sub = argv[1] if len(argv) > 1 else "list"
        if sub == "add" and len(argv) >= 4:
            title = argv[argv.index("--title") + 1] if "--title" in argv and argv.index("--title") + 1 < len(argv) else None
            rest = [a for i, a in enumerate(argv[3:], 3) if a not in ("--admin", "--title") and not (title and argv[i - 1] == "--title")]
            r = whatsapp.add(argv[2], " ".join(rest), "admin" if "--admin" in argv else "staff", title)
            print(f"{r['name']} ({r['role']}) on +{r['phone']}")
        elif sub in ("rm", "remove") and len(argv) >= 3:
            whatsapp.remove(argv[2])
            print("removed")
        elif sub == "key":
            print(whatsapp.key())
        elif sub == "group" and len(argv) >= 3 and argv[2] == "add" and len(argv) >= 5:   # batsy shop whatsapp group add ID@g.us "Name" [--mode general]
            mode = argv[argv.index("--mode") + 1] if "--mode" in argv and argv.index("--mode") + 1 < len(argv) else "general"
            print(whatsapp.group_add(argv[3], argv[4], mode))
        elif sub == "project" and len(argv) >= 4:   # batsy shop whatsapp project add|brief|log|docs|rebuild SLUG [FILE | --text "..."] [--internal]
            from batsy.shop import clientproject as cp

            act, slug = argv[2], argv[3]
            proj = next((g.get("project", slug) for g in whatsapp.groups().values() if g["slug"] == slug), slug)
            if act == "add":
                internal = "--internal" in argv
                if "--text" in argv:
                    r = cp.add(slug, "Note", argv[argv.index("--text") + 1], "Jonathan", not internal, proj, wait=True)
                else:
                    from pathlib import Path

                    r = cp.add_file(slug, Path(argv[4]).expanduser(), "Jonathan", not internal, proj, wait=True)
                print(r["say"])
            elif act == "brief":
                print(cp.brief(slug, internal="--internal" in argv) or "No brief yet.")
            elif act == "log":
                print(cp.log_text(slug) or "Nothing logged yet.")
            elif act == "docs":
                print("\n".join(cp.docs_list(slug)) or "No documents yet.")
        elif sub == "groups":
            for jid, g in whatsapp.groups().items():
                print(f"{g['mode']:<9} {g['slug']:<14} {jid}  {g.get('name', '')}")
        else:
            for p in whatsapp.people():
                print(f"+{p['phone']:<14} {p['role']:<6} {p['name']}")
            print("add: batsy shop whatsapp add 9198xxxxxxxx \"Name\" [--admin]   groups: batsy shop whatsapp groups | group add ID@g.us \"Name\" [--mode general]")
    elif cmd == "import-supabase":
        env = argv[argv.index("--env") + 1] if "--env" in argv else None
        print(import_supabase(env))
    else:
        print(__doc__)
        sys.exit(1)
