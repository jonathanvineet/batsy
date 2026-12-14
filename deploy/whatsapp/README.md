# Batsy in the DreamForge WhatsApp group

People in the company group write `@Batsy mark Rehaan's keychain delivered` (or just start with "batsy", or reply to one
of her messages) and she does it through the same ERP tools as the voice, acting as **that person**, with PrintDesk's
rights: staff handle orders, quotes and the queue; only the admin prints, stops, records payments or sees money.
Risky steps ask first: the same person replies "yes" to Batsy's message.

```
WhatsApp group ─► WAHA (Batsy's own spare number, on the HP :3000)
                    │ webhook  http://n8n:5678/webhook/waha
                    ▼
                  n8n (HP :5678)  "Batsy · WhatsApp group" workflow
                    │ only WA_GROUP_ID, only when mentioned / named / replied to; sender @lid -> phone
                    │ POST http://10.10.10.2:8765/api/shop/whatsapp   header X-Batsy-Key
                    ▼
                  Batsy on the workstation (batsy/shop/whatsapp.py) -> {reply}
                    ▼
                  n8n -> WAHA /api/sendText: quotes the message, @-tags the sender
```

Batsy can also post on her own: `whatsapp.say(app, "text")` -> `POST http://10.10.10.4:5678/webhook/batsy-says`.

Machines: **workstation** (Ubuntu, Batsy, 10.10.10.2 on the cable) and **HP** (Ubuntu, `jonathan@10.10.10.4`,
192.168.31.129 on the home LAN). The HP is not on Tailscale: reach it through the workstation.

## On the workstation

1. Pull the Batsy code with `batsy/shop/whatsapp.py`, then restart Batsy so `/api/shop/whatsapp` exists.
2. The key n8n will use: `batsy shop whatsapp key` (keep it out of chats and git).
3. Who may talk to her (phone with country code; 10 digits get 91 added):
   ```
   batsy shop whatsapp add 9198xxxxxxxx "Jonathan" --admin
   batsy shop whatsapp add 9198xxxxxxxx "Rehaan"
   batsy shop whatsapp            # list
   ```
   Names must match the people's names elsewhere in Batsy (confirmations are per person).
4. If ufw is active: `sudo ufw allow from 10.10.10.4 to any port 8765 proto tcp`.
5. Check from the HP later: `curl -s -X POST http://10.10.10.2:8765/api/shop/whatsapp` -> `403 WhatsApp bridge key needed.`

## On the HP

1. Docker (needs sudo):
   ```
   sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 curl openssl
   sudo usermod -aG docker jonathan   # then log out/in (or use sudo docker ...)
   ```
2. Copy this folder to `~/batsy-whatsapp`, then:
   ```
   cd ~/batsy-whatsapp && cp .env.example .env && chmod 600 .env
   ```
   Fill `.env`: `BATSY_KEY` (workstation step 2), `WAHA_API_KEY` and `WAHA_DASHBOARD_PASSWORD` (`openssl rand -hex 24` each).
   Leave `WA_GROUP_ID` empty for now.
3. `docker compose up -d` (n8n needs the folder writable by uid 1000: `mkdir -p n8n-data waha-sessions && sudo chown 1000:1000 n8n-data`).
4. **Link Batsy's number** (the spare SIM's WhatsApp, already set up on a phone, named "Batsy", with a profile picture):
   ```
   K=$(grep ^WAHA_API_KEY .env | cut -d= -f2)
   curl -s -X POST localhost:3000/api/sessions/start -H "X-Api-Key: $K" -H 'Content-Type: application/json' -d '{"name":"default"}'
   curl -s localhost:3000/api/default/auth/qr?format=image -H "X-Api-Key: $K" -o qr.png
   ```
   Open qr.png (or the dashboard http://192.168.31.129:3000/dashboard, user admin) and scan it from that phone:
   WhatsApp > Linked devices > Link a device. `curl -s localhost:3000/api/sessions/default -H "X-Api-Key: $K"` should
   say `WORKING`.
5. Add Batsy's number to the company group (from an admin's phone). Then find the group id:
   ```
   curl -s "localhost:3000/api/default/groups?limit=50" -H "X-Api-Key: $K" | python3 -m json.tool | grep -iE '"(id|subject|name)"'
   ```
   Put it in `.env` as `WA_GROUP_ID=1203630...@g.us`, then `docker compose up -d` (recreates n8n with it).
6. **n8n**: open http://192.168.31.129:5678 (or tunnel: `ssh -L 5678:10.10.10.4:5678 workstation.taila566eb.ts.net`),
   create the owner account, then import and switch on the workflow:
   ```
   docker compose exec n8n n8n import:workflow --input=/import/workflow.json
   docker compose exec n8n n8n update:workflow --id=batsyWhatsApp01 --active=true
   docker compose restart n8n
   ```
   (Or in the UI: Import from file > workflow.json > toggle Active.)
7. Test in the group: `@Batsy what's printing?` -> a reply quoting you within a few seconds. An unknown number gets
   "I don't know this number yet..." with the exact `batsy shop whatsapp add` line to run.

## Optional: Batsy posts on her own

In the workstation's `~/.config/batsy/config.toml`:
```toml
[shop]
whatsapp_notify = "http://10.10.10.4:5678/webhook/batsy-says"
```
Then `from batsy.shop import whatsapp; whatsapp.say(app, "Print done: Rehaan's keychain")` posts to the group
(nothing calls it yet; hooking it to print finished/failed and new site orders is the next step).

## When it doesn't answer

- n8n > Executions: did "WhatsApp message" fire? No: WAHA isn't linked (`/api/sessions/default`) or the hook URL is wrong.
- Fired but stopped at "Filter and identify": wrong `WA_GROUP_ID` (its log prints the group it saw), or Batsy wasn't
  mentioned/named/replied to.
- "Ask Batsy" failed: 403 = `BATSY_KEY` differs from `batsy shop whatsapp key`; connection refused = Batsy down or
  the firewall (workstation step 4).
- Batsy says "My brain is offline": `GROQ_API_KEY` missing in the workstation's `~/.config/batsy/env`.
- WhatsApp links like WhatsApp Web through an unofficial bridge: use only the spare number, never a personal one.
