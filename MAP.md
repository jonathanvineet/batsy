# Batsy: every module and what it does

Generated from each file's own description (2026-12-12).


## batsy/

- **__main__.py** (3 lines): (no description)
- **activity.py** (117 lines): What Batsy is doing in the background and what it's waiting on you for (shown on the screensaver).
- **agenda_short.py** (83 lines): To-dos in a few words, for the cockpit: "Workshop 4: protocol building and submission clinic (QoreChain Developer Fest)" -> "QoreChain dev fest workshop 4", with the day and time it's on ("Tue 6 PM"; the time from the tracked thing's timeline when the to-do ha
- **app.py** (2273 lines): Batsy runtime: wires voice, brain, tools, monitors and the local control socket together.
- **appapi.py** (159 lines): The few endpoints the new app (batsy/app_ui) needs that the old ones didn't give.
- **apps.py** (156 lines): Instant "open X" / "close X" without any AI: installed apps, folders and websites.
- **brain.py** (299 lines): The thinking part: a Claude agent loop. Memory is local (memory_store); each request carries only a small context block, and messages within one request's tool loop are append-only.
- **browser.py** (172 lines): What you're doing in the browser: Brave's own history on this laptop (page titles and addresses only, never passwords, cookies or what's on the pages), read-only and never sent anywhere by itself.
- **built_apps.py** (117 lines): Apps Batsy built (~/Batsy/<name>/, e.g. the gold XRF sample UI): "show me the UI for the gold project" finds the right one, starts it if it isn't running, and opens it on the laptop and the phone.
- **calc.py** (97 lines): Spoken arithmetic answered instantly, without any AI: "what is five plus five", "15% of 80", "square root of 144", "12 times 7 divided by 3". Returns None for anything that isn't plain math.
- **calib.py** (189 lines): Calibration prints, the OrcaSlicer way: a test model, sliced with your presets, then the G-code changed by height.
- **camera_mount.py** (223 lines): The camera mount: a NodeMCU (firmware/camera_mount) or an Arduino Uno (firmware/camera_mount_uno) with two servos, over its USB cable (the same one-line commands on both).
- **camera_view.py** (117 lines): Live camera window. Runs as its own process (`python -m batsy.camera_view`).
- **claude_code.py** (310 lines): Every Claude Code (Pro plan) call goes through here: exact token accounting, Batsy's own budgets, and the "running agents" list.
- **cli.py** (558 lines): Command line entry point.
- **cloud.py** (257 lines): Your Batman drive (/batman on the PC, 458 GB) as cloud storage for the phone app.
- **cockpit.py** (431 lines): The cockpit: everything at a glance on the laptop, full screen, when you leave the mouse and keyboard alone for a few seconds (overlay.cockpit_seconds, default 5). Any key or mouse movement closes it at once, and it never takes the keyboard, so nothing you typ
- **cockpit_window.py** (193 lines): The cockpit's window: full screen over everything, but it never takes the keyboard. It opens after a few seconds without mouse or keyboard and closes the moment you touch either, so whatever you were typing into keeps the focus and nothing you type is lost.
- **config.py** (255 lines): Paths and user configuration.
- **context.py** (200 lines): What Batsy knows right now, as a few short lines for the local model: the facts it answers from instead of guessing ("1 of 4 lithophanes printed, vinpa printing 39%", not "step 4 is drying").
- **context_words.py** (281 lines): The names in your life right now, so Batsy hears them right: what you're tracking (QoreChain, Scaler, Wispr), the people and things in your open to-dos (Noel John), who sends you files (Karan, Rehaan), the models you've had sent, and the sites you've been on.
- **cortex.py** (172 lines): The cortex: one mind that understands, acts and tells the truth about what it did.
- **cortex_tools.py** (510 lines): The hands of Batsy's brain: typed tools over everything it can do, each returning a short receipt.
- **discover.py** (257 lines): Batsy Discovery: a weekly Spotify playlist of songs you've never played, picked for your taste.
- **dock.py** (408 lines): Batsy's standby badge: the bat in the top-right corner while the overlay is closed.
- **docs.py** (451 lines): Documents and pictures on this laptop: find "this file", read it, learn it, and mark it up.
- **faces.py** (253 lines): Batsy knows your face: OpenCV's YuNet finds faces, SFace turns each into a 128-number fingerprint. Local, instant.
- **filament.py** (307 lines): Filament spools: what you have, what's in the printer, how much is left, and buying more before it runs out.
- **file_preview.py** (178 lines): Previews for the website's Files tab: a small picture of any received file, and a mesh for its 3D viewer.
- **focus.py** (162 lines): What you're talking about right now, so "it", "the file", "the print", "him" mean something.
- **gitops.py** (320 lines): Commit and push, done by Batsy itself (Claude never stages, commits or pushes: Jonathan's rule).
- **groq.py** (132 lines): Groq (free tier): Qwen 3.8 27B for everyday talk, under a second to the first word. Far smarter than the HP's 3B model, which stays the fallback. Needs GROQ_API_KEY in ~/.config/batsy/env (free at console.groq.com/keys).
- **guard.py** (66 lines): Claude Code PreToolUse hook: Claude may run any command anywhere, but risky ones need your spoken "yes".
- **home.py** (195 lines): Lights on the home network: an ESP32 with a tiny web page (GET /on, /off; the page says "Light status: ON").
- **idle.py** (27 lines): How long the user has been away from keyboard and mouse (ms), or None if we can't tell.
- **images.py** (331 lines): Find the *right* picture and facts for something.
- **inbox.py** (932 lines): Files in and out of this laptop, over Tailscale.
- **instant.py** (1209 lines): Instant answers: everyday requests handled by plain code, no AI, in milliseconds.
- **keyboard.py** (125 lines): Batsy typing for you: "type hello world", "press enter", "press control shift t", into whatever app has focus.
- **learner.py** (303 lines): Batsy getting faster from use: a log of every request (how it was answered, how long it took), remembered answers for general questions, and turning things you ask again and again into instant code.
- **learning.py** (420 lines): Learn once, run locally forever after.
- **lexicon.py** (292 lines): The words you use every day, so speech recognition gets them right: developers, 3D designers and modellers, and college students.
- **lifecycle.py** (66 lines): When and why this Batsy started, so it can say it's back after a restart and answer "have you restarted?".
- **llm_hosts.py** (177 lines): Where the local model runs: the HP laptop on the cable (10.10.10.4) when it's up, this laptop otherwise.
- **local_brain.py** (1152 lines): Local brain: a small model running in Ollama on this laptop. Free, offline, no limits.
- **macapi.py** (551 lines): The Mac app's link to Batsy (mac/ in this repo): Batsy's eyes, ears and hands on the Mac.
- **mail.py** (764 lines): Your Gmail, read and understood (read-only): what's important, what's due, and drafts for what you have to hand in.
- **memory_store.py** (316 lines): Local memory: every exchange and remembered fact lives in SQLite on this laptop.
- **missed.py** (42 lines): What Batsy said (or would have) while nobody was there to hear it, kept for when he's back.
- **model3d.py** (316 lines): Talk to the 3D viewer: open models, and turn everyday phrases into viewer commands without any AI.
- **moods.py** (350 lines): What a song FEELS like to the person listening, so the endless radio carries on that feeling (and that era), not just the same composer.
- **nudges.py** (119 lines): Batsy speaks up when something is worth it, and otherwise stays out of the way.
- **overlay.py** (399 lines): Daemon-side handle on the overlay process. Every call is fire-and-forget, and everything degrades to a no-op if the overlay is disabled or PySide6 isn't installed.
- **overlay_ui.py** (658 lines): Batsy's classic full-screen overlay: plain Qt painting, used when the GPU overlay (overlay_web.py) can't run. A separate process driven by JSON lines on stdin.
- **overlay_web.py** (286 lines): Batsy's full-screen overlay, drawn by the GPU: a Qt window holding the web UI in batsy/ui (three.js + HTML).
- **parcels.py** (178 lines): Parcels on their way, for the cockpit's Connected panel: shipping mails in your Gmail (mail.db) that give a courier tracking number (Robu's "shipped via Bluedart. Tracking # 90753210881"), and each one's courier status.
- **pc.py** (505 lines): Your desktop PC (Ubuntu, on the laptop's Ethernet port), controlled from the laptop over SSH.
- **persona.py** (215 lines): Who Batsy is when it talks: a person, not a readout. Used by the fast brain (Groq) for conversation, and to turn a tool's raw answer ("light drizzle, 24 to 30 degrees, 2 percent chance of rain") into a reply to what was actually asked ("should I bring my umbre
- **phone.py** (1481 lines): The phone app's link to Batsy: one small HTTP API for the Android widgets (android/ in this repo).
- **phonecall.py** (825 lines): Real phone calls from the Airtel SIM in the Android phone on the HP: Batsy talks and listens.
- **plate.py** (289 lines): Before anything is sliced: models you send wait for you, and you choose how each one sits on the bed.
- **presence.py** (464 lines): Batsy sees you: the Lenovo webcam watched quietly in the background (never in private mode).
- **preview.py** (258 lines): What the slicer made, as a real slicer shows it: every extrusion line with its feature type (outer wall, inner wall, infill, top surface, ironing, supports...) and its layer, read from OrcaSlicer's G-code comments (;TYPE:, ;Z:, ;HEIGHT:, ;WIDTH:).
- **printagent.py** (334 lines): Batsy's print expert: talking a print through like a person would, not by rules.
- **printer3d.py** (1151 lines): Your 3D printer on USB (Ender-5 Pro, Marlin 1.1.6): status, heating, moving, and printing, by voice.
- **printhost.py** (127 lines): The printer plugged into the HP (10.10.10.4) instead of this laptop: the HP streams the prints, so a print carries on whatever the laptop does (heat, restarts, a sleep). Batsy here still slices, starts, watches and controls them.
- **printplan.py** (248 lines): Print plans in plain words: how many copies, what size, and what it'll take.
- **printsearch.py** (515 lines): Find things to 3D print: Printables, MakerWorld (and Thingiverse with a free key), searched together.
- **printstream.py** (346 lines): Print a G-code file straight over USB (no copying to the printer's card), as its own process.
- **printweight.py** (58 lines): How many grams a model will take to print, before slicing it (the slicer then gives the exact figure).
- **projects.py** (1189 lines): Your projects: Batsy remembers what you're working on, finds it on GitHub and on the laptop from however you describe it, and gives you updates on it.
- **push.py** (99 lines): Push notifications to the Batsy app on your phone (iPhone home-screen app, iOS 16.4+, or Android Chrome).
- **received.py** (152 lines): Batsy's memory of every file it has received: what, from whom, when, how, and where every copy is.
- **remote.py** (292 lines): Running the laptop without being at it: everything that used to need you at the keyboard, done once, from a terminal (`batsy remote setup`), then managed from the website's Remote panel (batsy/web.py).
- **research.py** (905 lines): Batsy as a research assistant: several research topics at once, each kept apart, all written into the Obsidian brain by Batsy (Jonathan never writes there himself).
- **research_sources.py** (124 lines): Finding sources for a research: real papers (Semantic Scholar, arXiv: free, no keys) and the web.
- **research_talk.py** (690 lines): Talking to Batsy about a research: instant commands (no AI), a thinking partner on the free local AI, and Claude only when asked ("think hard", "go deeper", "find other ways").
- **router.py** (267 lines): What is this about? Batsy decides the topic of a sentence first, so a handler for something else can't grab it.
- **routines.py** (165 lines): Presets that run locally (zero tokens): good morning, good night, and user-defined routines.
- **safety.py** (48 lines): Spot shell commands that deserve a spoken 'are you sure?' before running.
- **saver.py** (357 lines): The screensaver as a live dashboard that Batsy can rebuild.
- **selfctl.py** (219 lines): Batsy controlling itself, by voice or typed (no AI, never improvised):
- **selftest.py** (441 lines): `batsy selftest`: check every part of Batsy on this laptop and say how to fix what's broken.
- **shop_tools.py** (89 lines): The company's ERP surface as voice/text tools. Seven tools with an `action` each: the model's list stays short. Every tool returns the receipt's honest state in words (drafted / needs your OK / queued / accepted / failed) via erp.spoken, and 'completed' only w
- **shopping.py** (725 lines): Shopping: find a product and compare its price on every store that sells it.
- **showcase.py** (195 lines): "Batsy, show what you can do": a narrated tour on a live dashboard, for showing Batsy off.
- **sidetab.py** (302 lines): Batsy's side tab: always on the right edge of the screen, under the corner bat, showing what Batsy is doing.
- **slicer.py** (1611 lines): Slicing 3D models for your printer with OrcaSlicer, using the presets you sent Batsy.
- **speech.py** (75 lines): Streaming text -> speakable sentences, with inline screen markers cut out. Shared by every brain.
- **spotify.py** (1032 lines): Spotify control through the Spotify Web API (Spotify Connect).
- **system.py** (99 lines): Built-in laptop actions that must never be improvised: a terminal running a command, the system update, and restarting or shutting down. Each one is visible (a terminal you can watch) or confirmed by voice first.
- **tasks.py** (407 lines): Recurring chores, projects and habits: Batsy keeps track and checks in with you (local, no tokens).
- **threemf.py** (204 lines): 3MF -> STL the way the format says, not "every mesh in the file, merged".
- **todos_done.py** (83 lines): Telling Batsy you did something ticks it off: "I got the documents from college" closes "go to college and get my documents" (it used to say "one less thing" and leave it open, then remind him to go the next time).
- **tracker.py** (978 lines): Things you're doing that Batsy keeps track of: a hackathon, a course, an application, a competition.
- **usage.py** (57 lines): Token accounting from usage.jsonl (one row per Claude request) for `batsy usage` and the screensaver.
- **vault.py** (394 lines): Batsy Brain: an Obsidian vault (~/Batsy/Brain) that Batsy writes, reads and keeps in sync.
- **vault_capture.py** (331 lines): Auto-capture: what happens in Batsy's day goes into the brain, summarised.
- **vault_daily.py** (183 lines): The brain's daily rhythm.
- **vault_index.py** (201 lines): Batsy reads its brain: every note is indexed (SQLite FTS5, in memory.db) so Batsy can search it, quote it and use it as context; and [[About Jonathan]] is two-way with Batsy's memory.
- **vault_layout.py** (214 lines): The parts of the vault that make it a good Obsidian vault from day one: Home, the guide, templates, Bases (live tables over note properties), Obsidian's settings (daily notes, attachments, graph colours, Batsy yellow), and the Git ignore list. `install` only c
- **vault_music.py** (162 lines): Music in the brain: everything you listen to on Spotify (any device, any way you started it), not just what Batsy played.
- **vault_seed.py** (154 lines): Fill a new brain with everything Batsy already knows, so it starts full, not empty: memory facts, projects, received files and senders, prints, the printer (settings, presets, what to change), the music taste profile, and daily notes for the past 30 days rebui
- **vault_talk.py** (222 lines): Talking to the brain, instantly (no AI): notes, project notes, "what did I do", "what do my notes say", opening notes in Obsidian, syncing.
- **viewer3d.py** (399 lines): Batsy's 3D viewer: exact geometry in trimesh, drawn by three.js (batsy/ui/viewer.js), driven over a local socket.
- **vocab.py** (119 lines): Phrases that mean "show me a picture of X" or "pull up X", matched locally (instant, no AI).
- **web.py** (716 lines): Batsy on the web, over Tailscale only: http://<this laptop>:8765/web
- **webdrive.py** (286 lines): Batsy Drive: a web drive on the tailnet (http://<laptop's Tailscale IP>:8766), served by the inbox's receiver.
- **webui.py** (209 lines): Qt WebEngine shell shared by the overlay and the 3D viewer window.
- **world.py** (166 lines): What Batsy knows right now, as facts with their ages: the one block every decision reads.

## batsy/voice/

- **clap.py** (181 lines): Clap clap: two sharp claps toggle the light (batsy/home.py), no wake word needed.
- **ears.py** (327 lines): Microphone input: always-on wake word spotting (Vosk, offline) and utterance recording with a simple VAD.
- **killword.py** (79 lines): The spoken kill switch: "Batsy, stop" works at any moment, even in the middle of the tour or a long search, when the voice loop is busy and not listening for commands.
- **personal.py** (185 lines): A wake detector trained only on YOUR "Batsy" (template matching, like the old Snowboy personal models).
- **stt.py** (261 lines): Speech-to-text, all local: Parakeet via sherpa-onnx (most accurate and fastest on CPU), faster-whisper, or Vosk (light fallback).
- **topics.py** (181 lines): Knowing your words: commands (sudo, Tailscale, git...) and your music (artists, Tamil film songs...).
- **tts.py** (253 lines): Speech output: Piper neural TTS (local, natural) with espeak-ng as a fallback.
- **voiceprint.py** (90 lines): Speaker check: Batsy only answers the enrolled voice, so song vocals, the TV, or its own voice coming back through the mic don't trigger it. Local (sherpa-onnx + a WeSpeaker model); off until you say "learn my voice".
- **wake.py** (132 lines): A dedicated "Batsy" keyword spotter (sherpa-onnx KWS, ~3M parameters, ~2% CPU), tuned to your voice.

## batsy/tools/

- **agenda.py** (54 lines): Agenda and presets for Claude: the same local store the good-morning / good-night routines use.
- **arduino.py** (163 lines): Arduino workflow on top of arduino-cli: find boards, write sketches, compile, upload, talk serial.
- **bench.py** (43 lines): How fast a host runs the local model: a fresh prompt (nothing cached) and the same conversation with a new question at the end (what Batsy's prompts look like turn to turn, when the model's cache is reused).
- **display.py** (46 lines): Put things on the screen overlay: a picture (looked up locally, so you never pay to see it) or a text card.
- **files.py** (119 lines): Reading and writing files directly (no shell quoting headaches when writing code).
- **keys.py** (31 lines): Typing into the user's focused app, for requests like "write a reply to this email" (batsy/keyboard.py).
- **memory.py** (53 lines): Memory tools. Storage is local SQLite (batsy.memory_store); relevant memories are attached to each request automatically, so these are only for saving, deliberate lookups and forgetting.
- **model_eval.py** (127 lines): Which local model is best for Batsy: speed and behaviour on real requests from the logs.
- **monitor.py** (240 lines): Watchers that run in the background and speak up: timers, custom monitors, and a health check.
- **music.py** (52 lines): Spotify tool for requests the local parser doesn't cover (moods, several songs, picking devices...).
- **pc.py** (35 lines): The desktop PC (Ubuntu, over SSH) for requests batsy/pc.py doesn't handle by itself.
- **portal_shot.py** (47 lines): Take a screenshot through the xdg-desktop-portal (works on GNOME Wayland, where gnome-screenshot can't).
- **screen.py** (189 lines): Let Claude see, on request only: the live camera window's latest frame, a webcam photo, or the screen.
- **shell.py** (135 lines): Shell access: foreground commands, background jobs, and self-restart.
- **skills.py** (124 lines): Self-written skills: Python code Batsy writes for itself, saved and reusable across sessions.
- **system.py** (98 lines): Live system monitoring: CPU, memory, temperatures, battery, disks, network, processes.
- **train_data.py** (257 lines): Training data for Batsy's own offline model: every real thing Jonathan said, with the reply Batsy SHOULD have given.
- **vault.py** (41 lines): Brain tools: Jonathan's Obsidian vault (~/Batsy/Brain). Search it, read a note, add to one.

## batsy/shop/

- **_fuzz.py** (17 lines): token_set_ratio without a hard dependency: rapidfuzz when it's installed (Batsy's venv has it), difflib otherwise.
- **api.py** (430 lines): /api/shop/... on Batsy's server (port 8765, the phone hub's): what PrintDesk Pro, the phone app and the cockpit use.
- **brain.py** (182 lines): The business brain: Batsy's local model first, Claude Code (on this workstation, your Pro plan) when it's hard.
- **cli.py** (161 lines): `batsy shop ...`: the company from the terminal.
- **cms.py** (188 lines): DreamForge website CMS from Batsy: `dreamforge_products` and their pictures in the `Website_Showcase_pics` bucket.
- **costing.py** (166 lines): What things cost.
- **db.py** (167 lines): business.db: the company's records, in Batsy's data folder (~/.local/share/batsy/shop/).
- **erp.py** (245 lines): The seam between Batsy and PrintDesk Pro (the ERP): identity mapping, receipts, confirmations, audit.
- **gcode.py** (83 lines): How much filament a G-code has used by a given point: the loss when a print is stopped part-way.
- **instagram.py** (309 lines): Instagram publishing through Meta's official "Instagram API with Instagram Login" (host graph.instagram.com).
- **jobs.py** (506 lines): The print queue, printing, and what every print cost.
- **ops.py** (607 lines): Operator intents: what Jonathan (or staff) actually asks for, as functions that return receipts (erp.receipt).
- **quote.py** (383 lines): The virtual slicer: a customer's file in, everything about printing it out, before anyone says yes.
- **reports.py** (122 lines): The money and the machine, over a period: what came in, what printing cost, what failures lost, expenses, profit, how busy the printer was, and which materials went where.
- **social.py** (402 lines): The social calendar (`social_posts`, the site's /instagram page) driven from Batsy, and the publisher.
- **supplyguard.py** (135 lines): SupplyGuard: the ERP's supply-risk service, reached at /api/agent/v1 on the site (read-only key for reports, a separate write key for events, an Idempotency-Key on every write).
- **sync.py** (291 lines): The bridge to the team's PrintDesk Pro (DreamForge) data in Supabase.
- **voice.py** (457 lines): The company by voice (besides the admin page / PrintDesk Pro):

## batsy/printhost/

- **bridge.py** (96 lines): The printer's USB port on the HP, for Batsy on the laptop (batsy/printhost.py). Runs on the HP:

## windows/batsywin/

- **__main__.py** (3 lines): (no description)
- **ambient.py** (184 lines): Batsy knows what you're working on: every few seconds the app in front, its window title, the page in the browser, and (when the window changed, or every 20 s) the text on it, read here by Windows' OCR. Only text leaves the PC for this, never a picture. Skippe
- **capture.py** (122 lines): Seeing the PC's screen: screenshots, the window in front, and reading text on this PC (Windows' own OCR).
- **client.py** (112 lines): Talks to Batsy's hub on the laptop (batsy/macapi.py and the phone API) over Tailscale. No token: the hub knows this PC is you by its Tailscale login.
- **commands.py** (107 lines): What Batsy asks this PC to do (a long poll on /api/mac/wait): take a screenshot, show a notification, ask yes / no, put text on the clipboard, open a page, say something, watch the screen. And the status for the tray menu.
- **config.py** (98 lines): Settings, in %APPDATA%\Batsy\settings.json. Everything here is changeable in Settings (the tray icon).
- **hotkeys.py** (199 lines): Global shortcuts and the talk key, from Settings. Uses the `keyboard` package (and `mouse` for the side buttons); both work in every app without admin rights.
- **main.py** (244 lines): Batsy for Windows: the bat in the tray. Start: pythonw Batsy.pyw (or Batsy.exe). See ../README.md.
- **settings.py** (240 lines): Settings (from the tray icon): the laptop, the talk key, every shortcut, how answers show, privacy.
- **speech.py** (40 lines): Speaking on the PC (Windows' own voices, through PowerShell's System.Speech: nothing to install).
- **talk.py** (139 lines): Hold the talk key (right Ctrl by default; any key or a mouse side button in Settings) and talk; let go and Batsy answers. Or press once to start and again to send. A tap, or the key used with another key (Ctrl+C), isn't talking; Esc cancels. The recording goes
- **ui.py** (544 lines): Everything you see: the answer card (HUD), the command bar, the area picker and Settings. Tk, on the main thread; other threads hand work to it with ui.call(fn, ...).
- **winapi.py** (234 lines): The bits of Win32 Batsy needs (ctypes only): the window in front, idle time, the lock screen, DPI, the clipboard's change counter, no-focus windows, start at login, one copy running.

## Other folders

- **batsy/ui/**: cockpit, drive, 3D viewer, overlay pages (HTML/JS)
- **batsy/phone_ui/**: the phone app pages served at /app/
- **batsy/web_ui/**: the website at /web
- **batsy/app_ui/**: newer app pages
- **android/**: the Android StandBy widget app (APK in android/dist)
- **mac/**: the Mac menu-bar app (Swift)
- **windows/**: the Windows tray app (Python)
- **browser-extension/**: browser extension
- **firmware/**: Arduino/ESP32 sketches: camera mount, light, servo test
- **packaging/**: desktop entry, config example, fan control
- **scripts/**: batsy-logs, dreamforge workstation check, ubuntu-system-setup (new)
- **tests/**: brain evals, ERP integration tests
- **notebooks/**: fine-tuning Batsy's own Qwen3 4B model on Colab
