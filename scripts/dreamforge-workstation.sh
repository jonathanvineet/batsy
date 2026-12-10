#!/usr/bin/env bash
# Run ON THE WORKSTATION (where Batsy's shop database and the printer live). One command, one report to paste back.
#   bash scripts/dreamforge-workstation.sh
# It does: adds Karan and Rehaan as STAFF (not admin), then runs the checks that can't run on the Mac.
# It writes nothing to the site's orders; the order check at the end is yours to do by hand.
# Change the two logins first if either signs in to Tailscale with a different account.
set -u
KARAN_LOGIN="${KARAN_LOGIN:-9226.karan@gmail.com}"
REHAAN_LOGIN="${REHAAN_LOGIN:-rehaanrafael.john@gmail.com}"
step() { printf '\n=== %s ===\n' "$1"; }

step "1. staff access"
batsy shop staff add "$KARAN_LOGIN" Karan >/dev/null && echo "added $KARAN_LOGIN as staff" || echo "FAILED: $KARAN_LOGIN"
batsy shop staff add "$REHAAN_LOGIN" Rehaan >/dev/null && echo "added $REHAAN_LOGIN as staff" || echo "FAILED: $REHAAN_LOGIN"
echo "now on the list:"; python3 - <<'PY'
import json, sqlite3, pathlib, os
p = pathlib.Path(os.environ.get("XDG_DATA_HOME", pathlib.Path.home() / ".local/share")) / "batsy/shop/business.db"
for r in sqlite3.connect(p).execute("select login, name, role from staff"): print(" ", *r)
PY

step "2. batsy selftest (printer, slicer, voice, GUI as available)"
batsy selftest --all 2>&1 | tail -40

step "3. site database and sync: batsy shop reconcile"
batsy shop reconcile 2>&1 | tail -30
echo "(site gateway:)"; curl -s -m 5 http://127.0.0.1:3000/api/db/_status | head -c 600; echo

step "4. integration tests (fakes) on this machine"
python3 -m unittest tests.test_erp_integration 2>&1 | tail -4

cat <<'TXT'

=== by hand (needs you) ===
 a. On PrintDesk, make a test quote, confirm it, then run `batsy shop reconcile` again: it should report "everything agrees".
 b. Ask Karan and Rehaan to open http://<workstation>:3000 over Tailscale: they should land in as staff.
 c. Instagram / SupplyGuard: yours, per INTEGRATION.md.
Paste everything above back into the chat.
TXT
