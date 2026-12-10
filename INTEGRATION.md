# DreamForge: Batsy <-> PrintDesk Pro (ERP) integration

Code: `batsy/shop/{erp,ops,cms,social,instagram,supplyguard,_fuzz}.py`, `batsy/shop_tools.py`, hooks in `sync.py`, `api.py`, `cli.py`,
`cortex_tools.py`. ERP side: `printdesk-pro/supabase/migrations/20261210000000_social_publishing.sql`, `src/lib/batsy.ts` (`erp()`), types.
Tests: `python3 -m unittest tests.test_erp_integration -v` (42 tests, fakes only: no network, printer or Instagram account).

## Entry points (all one door: `ops.dispatch` -> receipt)
Voice/text: 7 tools `erp_orders erp_quote erp_production erp_reports erp_supply erp_site erp_social` (offered when the request is about the
company). Web: `POST /api/batsy/erp {group, action, args}` (PrintDesk's proxy -> `/api/shop/erp`), helper `erp()` in `src/lib/batsy.ts`.
Terminal: `batsy shop erp <group> <action> '{json}'`, `batsy shop reconcile`, `batsy shop instagram ...`, `batsy shop supply`.
Receipt states, said aloud as such: drafted, awaiting_approval ("Needs your OK"), queued, accepted ("not finished yet"), completed, failed.

## Who owns what (also in `erp.py`)
| Value | Owner | Rule |
|---|---|---|
| order record, due, notes, customer | ERP | Batsy mirrors when linked |
| agreed price (`quoted_price`) | ERP | imported as `price_override` on link; never overwritten by a Batsy estimate |
| price list (`pricing_rates`) | ERP | Batsy reads every 5 min; `admin/rates` changes Batsy's copy only (reported as an issue) |
| model files, slices, jobs, runs, printer | Batsy | |
| status | ERP for unlinked; Batsy for production states of linked orders | "printing" can't be set by hand on a linked order |
| production_cost, grams, hours | Batsy | written back after each change |
| failed_prints | both | team entries kept; one matching a Batsy run (±1 h, ±20 % grams) is marked `duplicate_of` and not costed twice |
| payments | Batsy only | the ERP has no payment column. Recording != collecting (`orders/collect` needs a provider; none exists) |
| products, social calendar | ERP | Batsy edits through the gateway after preview + confirmation |
Identity: `erp_links(erp_id UUID, order_id int)`; part, job, run ids are separate. `erp.link` is serialised and idempotent; ERP order creation
looks for its `[Batsy PD-...]` marker before POSTing, so a lost response can't make a second order; write-back is a compare-and-set on
`updated_at` and re-reads on conflict (3 tries, then queued for retry and shown by `batsy shop reconcile`).

## Out of scope (decided 2026-12-10)
- **Payment collection**: skipped. Recording payments works; `orders/collect` just reports that no provider is configured.
- **SupplyGuard**: skipped completely. `supplyguard.py` and its tool/hook are inert unless `supplyguard.json` or `SUPPLYGUARD_*` is set; its endpoint paths were never verified
  against a real API. Safe to delete (`supplyguard.py`, the `supply` group in `ops._groups`, `erp_supply` in `shop_tools.py`, the call in `jobs.close`).

- **Instagram go-live** (Meta app, account, token, a first real post) and **SupplyGuard**: the owner is doing these. The code and tests are in place; steps are under "To make it live".

## Workstation script
`bash scripts/dreamforge-workstation.sh` (on the workstation): adds Karan and Rehaan as staff, runs `batsy selftest --all`, `batsy shop reconcile`,
checks the site gateway, reruns the tests, and prints one report. Override `KARAN_LOGIN` / `REHAAN_LOGIN` if their Tailscale logins differ.

## Coverage matrix
V = verified by the test suite against fakes. I = implemented, **not verified against the real service**. N = not implemented.
| Page / family | Batsy tool (group/action) | Roles | V/I/N |
|---|---|---|---|
| Orders: find, create, edit, status, deliver, cancel | orders/* | staff: find/create/edit text; admin: price, status-sensitive | V |
| Orders: link ERP order, reconcile | orders/link, reports/reconcile | staff link; admin reconcile | V |
| Orders: delete (also deletes site row) | orders/delete | admin + confirm | V (fake ERP) |
| Payments: record / balance | orders/pay, balance | admin + confirm, idempotency key | V |
| Payments: collect | orders/collect | n/a | N (reports "no provider") |
| Quote: manual grams/hours, attach model, options, status, reprice, quick | quote/* | staff | V manual/status/quick; model attach V with slicing stubbed; **real OrcaSlicer I** |
| Quote: dimensions/fit/warnings/previews/toolpaths | in `quote/status` record + existing `/api/shop/part/*` | staff | I (existing endpoints, not re-tested) |
| Production: queue/status, move, batch, reprint, cancel | production/* | admin | V |
| Production: start (exact job + bed clear + recheck) | production/start | admin + confirm + bed_clear | V with a fake printer; **real printer I** |
| Production: pause/resume/stop | production/control | admin, no confirmation (fast stop) | V |
| Run outcome, failure reasons, hand-logged failures | production/outcome, log_failure | staff/admin | V |
| Dashboard (site numbers) vs P&L (Batsy numbers) | reports/dashboard, pnl | admin | V (sources named in the reply) |
| Outstanding, expenses, utilisation, losses, spools, rates, customers, staff, audit | reports/misc | admin | V (owed), I (rest: thin wrappers) |
| Admin writes: rates, staff, expenses | admin/* | admin + confirm | V staff role denial; I rest |
| /brain suggestions | existing `/api/shop/brain/apply` | admin, explicit | unchanged |
| SupplyGuard reads/events/idempotency/missing-config detection | supply/* | admin | V vs fake server; **I: no Agent API or migration exists in either repo, endpoint paths are guesses in `supplyguard.PATHS`** |
| SupplyGuard consumption from runs | `supplyguard.report_run`, called from `jobs.close` | n/a | V; sends only with a write key and a `supply_spool_map` entry |
| CMS products list/preview/create/update/delete | cms/* | admin + confirm | V (picture upload, cleanup, shared pictures) |
| CMS "listing from a model/print/media" | cms/preview `from_order`, `image` | | partial: title from an order, picture from a file |
| Instagram calendar draft/revise/preview/cancel | social/* | staff draft; admin approve | V |
| Printables discovery | social/models (`/api/scraper`) | staff | I (scraper not run) |
| Instagram publish: image, carousel, reel, story containers | instagram.py | admin approve | V vs fake Graph API; **I live**; story caption deliberately omitted |
| Approval bound to version; scheduling; tz; retries; dedupe; reconcile; expired token; mismatch | social.tick | | V |
| Edit/delete published, comments, insights, DMs | social/capability | | edit/delete: Instagram's API doesn't support (stated); others N (stated) |
| Web UI | /instagram shows each post's publish state (waiting, processing, sending, awaiting confirmation, published + permalink, failed + reason); `erp()` helper for the rest | | V typecheck only; drafts have Preview / Approve & schedule / Confirm buttons (admin only, enforced by Batsy); printing is operated on the existing /printer page |
| Offline printing, existing sync | unchanged; retry queue untouched | | V (conflict + lost response cases) |

## To make it live
1. **Migration** `20261210000000_social_publishing.sql` in Supabase (additive; rollback notes inside). Without it Instagram drafts fail on missing columns.
2. **Instagram**: a Meta app with "Instagram API with Instagram Login", the account switched to professional, scopes
   `instagram_business_basic` + `instagram_business_content_publish` (app review for anyone but app testers). Then on the workstation:
   `INSTAGRAM_APP_ID=.. INSTAGRAM_REDIRECT=.. batsy shop instagram login-url`, open it, then `INSTAGRAM_APP_SECRET=.. ... batsy shop instagram code <code>`
   (or `INSTAGRAM_TOKEN=<long-lived> batsy shop instagram token`). The token file is `~/.local/share/batsy/shop/instagram.json` (0600). Media must be
   public https URLs (JPEG for images). Posting limit used: 50 per 24 h (Meta's pages disagree: 50/100).
3. **SupplyGuard**: needs the Agent API deployed; then `supplyguard.json` `{url, read_key, write_key}` in the shop data dir (or env `SUPPLYGUARD_*`), correct `PATHS`.
4. **Payments collection**: set `payment_provider` and write a connector (none exists).
5. Restart Batsy (the scheduler starts with the shop API). Rebuild/restart PrintDesk only for the types/helper (no behaviour change).
Rollback: nothing destructive was changed; delete `erp_links` rows is harmless; remove the instagram.json to disconnect; the migration columns may stay.

## Known gaps / risks
- The conditional write-back (`updated_at=eq.`) is verified against a fake; check it against the live gateway once (`batsy shop reconcile` and one confirmed order).
- Real slicing, the printer, OrcaSlicer, Printables scraping and Instagram were not run (no hardware/accounts/dependencies here).
- Customer names appear in receipts that the local model sees; the Claude Code path already receives only what the brain builds. Not audited further.
- `erp_orders find` shows staff all orders (the existing `/api/shop/orders` does too).
