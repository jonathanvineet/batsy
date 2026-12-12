"""Command line entry point.

  batsy            run the voice assistant (wake word "Batsy")
  batsy chat       type to Batsy (talks to the running voice daemon if there is one)
  batsy ask TEXT   one-off request
  batsy doctor     check microphone, models, API key and tools
  batsy reset      archive the conversation and start fresh
  batsy usage      tokens used today / this week / all time
  batsy spotify-login   connect Batsy to your Spotify account (one time)
"""
import argparse
import json
import fcntl
import logging
import os
import shutil
import sys
import threading
from pathlib import Path

from batsy.config import CONFIG_DIR, DATA_DIR, MODELS_DIR, Config


def _setup_logging(verbose: bool) -> None:
    handlers = [logging.FileHandler(DATA_DIR / "batsy.log")]
    if verbose:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpx2", "anthropic", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _require_key() -> None:
    if Config.load().get("brain.engine") != "claude":
        return  # local brain needs no key
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        sys.exit(f"No Claude API key. Put ANTHROPIC_API_KEY=sk-ant-... in {CONFIG_DIR / 'env'} (chmod 600).")


def _single_instance():
    fh = open(DATA_DIR / "batsy.lock", "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("Batsy is already running. Use `batsy chat` to type to it.")
    return fh


def cmd_run(cfg, args) -> None:
    _require_key()
    if getattr(args, "worker", False):  # the supervised process that does the work
        _crash_reporting()
        from batsy.app import Batsy

        if cfg.get("voice").get("headless"):  # the HP standing in: no microphone, no screen
            Batsy(cfg, voice=False).run_headless()
        else:
            Batsy(cfg, voice=True).run_voice()
        return
    lock = _single_instance()  # noqa: F841 - held for the life of the process
    _fh = logging.FileHandler(DATA_DIR / "supervisor.log")
    _fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(_fh)
    logging.getLogger().setLevel(logging.INFO)
    _protect_data()
    logging.getLogger().removeHandler(_fh)
    _supervise(args)


def _protect_data() -> None:
    """Before Batsy starts: bring home anything the HP did while it stood in, and repair a damaged database from
    the HP's live copy (batsy/durable.py). Neither may stop Batsy from starting."""
    import subprocess

    from batsy import durable

    log = logging.getLogger("batsy")
    for step in (durable.reclaim, durable.heal, durable.heal_brain):
        try:
            step()
        except Exception:
            log.exception("data protection: %s", step.__name__)
    try:
        durable.write_litestream_config()
        subprocess.run(["systemctl", "--user", "restart", "batsy-litestream"], capture_output=True, timeout=30)
    except Exception:
        log.exception("data protection: litestream")


def _crash_reporting() -> None:
    """Native crashes (audio, speech models, Qt) leave a trace in crash.log; thread errors go to batsy.log."""
    import faulthandler

    faulthandler.enable(open(DATA_DIR / "crash.log", "a"))
    import signal

    faulthandler.register(signal.SIGUSR2, open(DATA_DIR / "threads.log", "a"), all_threads=True)  # kill -USR2: where it's stuck
    log = logging.getLogger("batsy")
    threading.excepthook = lambda a: log.error("thread %s crashed", a.thread.name if a.thread else "?",
                                               exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


def _supervise(args) -> None:
    """Run Batsy in a child process and bring it back if it ever dies. Backs off if it keeps crashing,
    and tells you (desktop notification) instead of looping silently."""
    import signal
    import subprocess
    import time

    log = logging.getLogger("batsy")
    fh = logging.FileHandler(DATA_DIR / "supervisor.log")  # restarts, failover hand-backs, data repairs
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(fh)
    logging.getLogger().setLevel(min(logging.getLogger().level or logging.INFO, logging.INFO))
    argv = [sys.executable, "-m", "batsy"] + (["-v"] if args.verbose else []) + ["run", "--worker"]
    crashes: list[float] = []
    child = None

    def stop(*_):
        if child and child.poll() is None:
            child.terminate()
            try:
                child.wait(10)
            except subprocess.TimeoutExpired:
                child.kill()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)

    import threading as _t

    handing_back = _t.Lock()  # held while the HP's data comes home: no worker starts meanwhile

    def split_brain_guard():
        """If the HP took over while this Batsy was hung, two Batsys would write different data. Every minute:
        if the HP is running Batsy, this one steps down, brings the HP's data home, and starts again."""
        from batsy import durable

        while True:
            time.sleep(60)
            try:
                if durable.hp_active():
                    log.warning("the HP is running Batsy: stopping here to take its data back")
                    with handing_back:
                        if child and child.poll() is None:
                            child.terminate()
                            child.wait(30)
                        durable.reclaim()
            except Exception:
                log.exception("split-brain guard")

    _t.Thread(target=split_brain_guard, daemon=True, name="split-brain-guard").start()
    while True:
        with handing_back:
            started = time.time()
            child = subprocess.Popen(argv)
        try:
            code = child.wait()
        except KeyboardInterrupt:
            stop()
        if code == 0:
            return
        now = time.time()
        crashes = [t for t in crashes if now - t < 600] + [now]
        delay = [1, 2, 5, 15, 30, 60][min(len(crashes) - 1, 5)] if now - started < 120 else 1
        log.error("Batsy stopped unexpectedly (exit %s); restarting in %ss (see crash.log)", code, delay)
        if len(crashes) == 3:
            subprocess.run(["notify-send", "-a", "Batsy", "Batsy keeps restarting",
                            f"It crashed {len(crashes)} times in 10 minutes. Details: {DATA_DIR / 'batsy.log'}"],
                           stderr=subprocess.DEVNULL, check=False)
        time.sleep(delay)


def _local_turn(app, text: str) -> None:
    def say(sentence):
        print(f"Batsy: {sentence}")
        app.speaker.say(sentence)

    if not app.local_command(text):
        app.run_turn(text, "typed", say, threading.Event(), app._confirm_console)
    app.speaker.wait_idle()


def cmd_chat(cfg, args) -> None:
    from batsy.app import ask_daemon

    if ask_daemon("", speak=False):
        print("Connected to the running Batsy. Ctrl+D to quit.")
        remote = True
    else:
        _require_key()
        lock = _single_instance()  # noqa: F841
        from batsy.app import Batsy

        app = Batsy(cfg, voice=False, speak=args.speak)
        remote = False
        print("Batsy (text mode). Ctrl+D to quit.")
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not text:
            continue
        if remote:
            ask_daemon(text, speak=args.speak)
        else:
            _local_turn(app, text)


def cmd_stop(cfg, args) -> None:
    """Stop the conversation: Batsy stops talking, cancels what it's doing and stops listening (for a hotkey)."""
    from batsy.app import ask_daemon

    if not ask_daemon("stop"):
        print("Batsy isn't running.")


def cmd_listen(cfg, args) -> None:
    """Listen now, no wake word: push-to-talk (bound to Super+B)."""
    from batsy.app import listen_now

    if not listen_now():
        print("Batsy isn't running.")


def cmd_type(cfg, args) -> None:
    """Type a request to Batsy (bound to Super+T). A small box of its own: GNOME gives keyboard focus to a window
    started from a shortcut, but not to Batsy's overlay, which is already running in the background."""
    import shutil
    import subprocess

    from batsy.app import listen_now, send_typed

    text = " ".join(args.text or [])
    if not text and shutil.which("zenity") and (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        p = subprocess.run(["zenity", "--entry", "--title=Batsy", "--text=Type to Batsy", "--width=520",
                            "--ok-label=Send"], capture_output=True, text=True)
        text = p.stdout.strip()
        if not text:
            return
    ok = send_typed(text) if text else listen_now("type")  # no zenity: the overlay's own box
    if not ok:
        print("Batsy isn't running.")


def cmd_ask(cfg, args) -> None:
    from batsy.app import ask_daemon

    text = " ".join(args.text)
    if ask_daemon(text, speak=args.speak):
        return
    _require_key()
    lock = _single_instance()  # noqa: F841
    from batsy.app import Batsy

    _local_turn(Batsy(cfg, voice=False, speak=args.speak), text)


def cmd_reset(cfg, args) -> None:
    from batsy.app import ask_daemon
    from batsy.memory_store import get_store

    if not ask_daemon("new conversation"):
        get_store().new_session()
    print("Fresh conversation. Everything stays stored locally and searchable.")


def cmd_usage(cfg, args) -> None:
    from batsy import usage

    st = usage.stats()
    for label, key in (("today", "today"), ("last 7 days", "week"), ("all time", "all")):
        t = st[key]
        print(f"{label:12} {t['requests']:5} requests | {t['tokens']:>10,} tokens (input {t['in']:,}, cached "
              f"{t['cache_read']:,}, cache write {t['cache_write']:,}, output {t['out']:,}) | ≈ ${t['cost']:.2f}")


def cmd_vocab(cfg, args) -> None:
    from batsy.vocab import get_vocab

    v = get_vocab()
    if args.forget:
        print("Removed." if v.forget(args.forget) else "No such phrase.")
        return
    for r in v.list():
        print(f"{'learned' if r['learned'] else 'built-in':8} {r['intent']:8} used {r['uses']:3}x  {r['template']}")


def cmd_skills(cfg, args) -> None:
    from batsy.learning import SkillBook, claude_cli

    book = SkillBook(claude_cli)
    if args.forget:
        print("Removed." if book.forget(args.forget) else "No such skill.")
        return
    rows = book.listing()
    if not rows:
        print("No skills learned yet.")
    for r in rows:
        state = "DISABLED" if r["disabled"] else ("not a learned skill" if r["problem"] else "ok")
        print(f"{r['name']:28} {state:10} worked {r['successes']}x, failed {r['failures']}x")
        for t in r["triggers"][:4]:
            print(f"    “{t}”")


def cmd_speed(cfg, args) -> None:
    """How fast Batsy answers (per route: time to the first word and to the end), where the local model runs,
    and where Claude's tokens go."""
    import collections
    import json
    import sqlite3
    import statistics
    import time

    from batsy import llm_hosts
    from batsy.config import DATA_DIR
    from batsy.usage import USAGE_FILE

    since = time.time() - args.days * 86400
    db = sqlite3.connect(str(DATA_DIR / "requests.db"))
    has_first = "first" in [r[1] for r in db.execute("PRAGMA table_info(requests)")]  # added by Batsy on start
    rows = db.execute(f"SELECT route, secs, {'first' if has_first else 'NULL'} FROM requests WHERE t > ?",
                      (since,)).fetchall()
    by = collections.defaultdict(lambda: ([], []))
    for route, secs, first in rows:
        by[route][0].append(secs or 0)
        if first is not None:
            by[route][1].append(first)

    def mid(v):
        return f"{statistics.median(v):5.1f}s" if v else "    -"

    def p90(v):
        return f"{sorted(v)[int(len(v) * .9)]:5.1f}s" if v else "    -"

    print(f"Last {args.days} days: {len(rows)} requests. Local model on {llm_hosts.best(cfg)}\n")
    print(f"  {'route':9} {'count':>5}   first word (median / p90)   done (median / p90)")
    for route, (done, first) in sorted(by.items(), key=lambda x: -len(x[1][0])):
        print(f"  {route:9} {len(done):5}   {mid(first)} / {p90(first)}             {mid(done)} / {p90(done)}")
    runs, tokens = collections.Counter(), collections.Counter()
    try:
        for line in USAGE_FILE.read_text().splitlines():
            u = json.loads(line) if line.strip() else {}
            if u.get("t", 0) > since and u.get("model") == "claude-code":
                k = (u.get("label") or "?").split(":")[0][:30]
                runs[k] += 1
                tokens[k] += u.get("in", 0) + u.get("out", 0) + u.get("cache_write", 0)
    except OSError:
        pass
    print(f"\nClaude: {sum(runs.values())} runs, {sum(tokens.values()):,} tokens")
    for k, n in tokens.most_common(10):
        print(f"  {k:30} {runs[k]:4} runs  {n:>9,} tokens")


def cmd_vault(cfg, args) -> None:
    """The brain (Obsidian vault): seed it, search it, summarise a day, sync it."""
    import datetime as dt

    from batsy import vault, vault_daily, vault_index, vault_seed

    vault.configure(cfg)
    vault_daily._cfg = cfg
    what = args.action
    if what == "seed":
        print(vault_seed.seed(cfg))
    elif what == "search":
        vault_index.reindex()
        for h in vault_index.search(" ".join(args.text), 8):
            print(f"{h['path']}\n    {h['snippet']}")
    elif what == "daily":
        day = dt.date.fromisoformat(args.text[0]) if args.text else vault.today()
        vault_daily.end_of_day(day)
        print(vault.read(vault.daily_path(day)))
    elif what == "weekly":
        day = dt.date.fromisoformat(args.text[0]) if args.text else vault.today()
        vault_daily.weekly(day)
    elif what == "sync":
        print(vault.sync(force=True))
    elif what == "open":
        vault.open_note()
    else:
        print(f"Brain: {vault.ROOT}  ({sum(1 for _ in vault.ROOT.rglob('*.md'))} notes)")


def cmd_projects(cfg, args) -> None:
    from batsy import projects

    if args.scan or args.find or args.update:
        idx = projects.build_index(cfg) if args.scan else projects.index(cfg)
        if args.scan:
            kinds: dict[str, int] = {}
            for c in idx["candidates"]:
                kinds[c["source"]] = kinds.get(c["source"], 0) + 1
            print(f"GitHub user: {idx['user'] or '(unknown: set [github] user)'}; "
                  f"{len(idx['candidates'])} projects ({', '.join(f'{v} {k}' for k, v in kinds.items())})")
    if args.find:
        r = projects.identify(args.find, cfg)
        print(("Best: " if r["confident"] else "Unsure; best guess: ") + (projects.label(r["best"]) if r["best"] else "none"))
        for o in r["options"][1:]:
            print("   or:", projects.label(o))
        return
    if args.update:
        store = projects.Store()
        p = store.find(args.update)
        if p is None:
            r = projects.identify(args.update, cfg)
            p = dict(r["best"], title=r["best"]["name"]) if r["best"] else None
        if p is None:
            print("No project like that.")
            return
        spoken, card = projects.summary(p, projects.activity(p))
        print(spoken + "\n\n" + card)
        return
    rows = projects.Store().all()
    if not rows:
        print('No tracked projects yet. Say "Batsy, I\'m doing a project on ..."')
    for p in rows:
        print(f"{p['title']:32} {p.get('repo') or '-':40} {projects.short_path(p['path']) if p.get('path') else '-'}")


def cmd_spotify_login(cfg, args) -> None:
    from batsy.spotify import Spotify, login

    login(cfg)
    devs = Spotify(cfg).devices()
    print("Spotify devices online now:", ", ".join(d["name"] for d in devs) or "none (open Spotify on the iPad)")


def cmd_doctor(cfg, args) -> None:
    def check(label, ok, hint=""):
        print(f"  [{'ok' if ok else '!!'}] {label}" + ("" if ok else f"  -> {hint}"))

    print("Batsy doctor")
    if cfg.get("brain.engine") == "claude":
        check("Claude API key", bool(os.environ.get("ANTHROPIC_API_KEY")), f"add ANTHROPIC_API_KEY to {CONFIG_DIR / 'env'}")
        print(f"  model: {cfg.get('claude.model')} (effort {cfg.get('claude.effort')})")
    else:
        import json
        import urllib.request

        try:
            with urllib.request.urlopen(cfg.get("local.url") + "/api/tags", timeout=3) as r:
                names = [m["name"] for m in json.loads(r.read()).get("models", [])]
            check(f"local model {cfg.get('local.model')} (Ollama)", any(n.startswith(cfg.get("local.model")) for n in names),
                  f"ollama pull {cfg.get('local.model')}")
        except Exception:
            check("Ollama running", False, "sudo systemctl enable --now ollama")
        check("Claude Code for 'ask Claude' (optional, uses your Pro plan)", bool(shutil.which("claude")),
              "npm install -g @anthropic-ai/claude-code, then run claude once to log in")
    try:
        import sounddevice as sd

        dev = sd.query_devices(kind="input")
        check(f"microphone: {dev['name']}", True)
    except Exception as e:
        check("microphone", False, f"{e} (dnf install portaudio; pip install sounddevice)")
    vosk_dir = MODELS_DIR / cfg.get("voice.vosk_model")
    check(f"wake word model {vosk_dir.name}", vosk_dir.exists(), "run install.sh")
    from batsy import inbox

    ok, fix = inbox.check()
    check("Tailscale file sharing (send files to and from this laptop)", ok, fix)
    try:
        import faster_whisper  # noqa: F401
        check("faster-whisper speech recognition", True)
    except Exception:
        check("faster-whisper", False, "pip install faster-whisper (falls back to Vosk)")
    voice = MODELS_DIR / "piper" / f"{cfg.get('voice.piper_voice')}.onnx"
    check(f"piper voice {voice.name}", voice.exists(), "run install.sh (falls back to espeak-ng)")
    for tool, hint in [("arduino-cli", "install.sh installs it to ~/.local/bin"),
                       ("espeak-ng", "dnf install espeak-ng"), ("pw-play", "dnf install pipewire-utils"),
                       ("notify-send", "dnf install libnotify"), ("gnome-screenshot", "dnf install gnome-screenshot"),
                       ("ffmpeg", "dnf install ffmpeg-free"), ("ydotool", "dnf install ydotool (optional)")]:
        check(tool, bool(shutil.which(tool) or os.path.exists(os.path.expanduser(f"~/.local/bin/{tool}"))), hint)
    from batsy.spotify import Spotify, SpotifyError

    sp = Spotify(cfg)
    if not sp.ready():
        check("Spotify", False, "set [spotify] client_id in config.toml, then run: batsy spotify-login")
    else:
        try:
            devs = sp.devices()
            check(f"Spotify devices: {', '.join(d['name'] for d in devs) or 'none online'}", bool(devs),
                  "open Spotify on the iPad")
        except SpotifyError as e:
            check("Spotify", False, str(e))
    try:
        import cv2  # noqa: F401
        check("opencv (camera window)", True)
    except Exception:
        check("opencv (camera window)", False, "pip install opencv-python")
    from batsy.camera_view import find_camera, list_cameras

    cams = list_cameras()
    check(f"cameras: {'; '.join(cams) or 'none'} -> using /dev/video{find_camera(cfg.get('camera.name'))}", bool(cams),
          "plug in the webcam")
    try:
        import grp

        check("serial access (dialout group)", "dialout" in [grp.getgrgid(g).gr_name for g in os.getgroups()],
              "sudo usermod -aG dialout $USER, then log out and back in")
    except KeyError:
        pass


def main() -> None:
    from batsy import durable

    durable.harden()  # every database: WAL + synchronous=FULL (batsy/durable.py)
    if len(sys.argv) > 1 and sys.argv[1] == "print":  # `batsy print info|slice ...`: the print expert's tool
        from batsy import printagent

        Config.load()
        printagent.cli(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "mail":  # `batsy mail login|check|list`: your Gmail (read-only)
        from batsy import mail

        mail.cli(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "research":  # `batsy research fetch|add-finding|...`: the research tool
        from batsy import research

        research.cli(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "3d":  # `batsy 3d ...`: drive the 3D viewer (used by Claude Code)
        import json

        from batsy.model3d import VIEWER, find_model

        Config.load()
        args = sys.argv[2:] or ["info"]
        if args[0] == "open":
            path = Path(args[1]).expanduser() if len(args) > 1 else find_model("this model")
            reply = VIEWER.open(path) if path else {"error": "no model found"}
        elif args[0] == "cmd":
            reply = VIEWER.send(json.loads(args[1]))
        else:
            reply = VIEWER.send({"cmd": args[0]})
        print(json.dumps(reply, indent=1))
        if args[0] == "open" and VIEWER.proc:  # started from a terminal: keep the window until it's closed
            VIEWER.proc.wait()
        return
    if len(sys.argv) > 1 and sys.argv[1] == "remote":  # `batsy remote setup|status`: run the laptop from anywhere
        from batsy import remote

        Config.load()
        if sys.argv[2:3] == ["setup"]:
            remote.setup()
        else:
            print(json.dumps(remote.status(), indent=1))
        return
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":  # `batsy selftest [--gui --voice --claude --arduino --all]`
        from batsy import selftest

        selftest.main(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "saver":  # `batsy saver get|set|preview`
        from batsy import saver

        Config.load()
        saver.cli(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "shop":  # `batsy shop ...`: the 3D printing company (batsy/shop/)
        from batsy.shop import cli as shop_cli

        Config.load()
        shop_cli.main(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "doc":  # `batsy doc ...`: document tools (used by Claude Code)
        from batsy import docs

        Config.load()
        docs.cli(sys.argv[2:])
        return
    parser = argparse.ArgumentParser(prog="batsy", description="Batsy voice assistant")
    parser.add_argument("-v", "--verbose", action="store_true", help="log to the terminal too")
    sub = parser.add_subparsers(dest="cmd")
    p = sub.add_parser("run", help="voice assistant (default)")
    p.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    p = sub.add_parser("chat", help="type to Batsy")
    p.add_argument("--speak", action="store_true", help="also speak replies aloud")
    p = sub.add_parser("ask", help="one-off request")
    p.add_argument("text", nargs="+")
    p.add_argument("--speak", action="store_true")
    sub.add_parser("doctor", help="check the setup")
    sub.add_parser("reset", help="start a fresh conversation")
    sub.add_parser("stop", help="stop the conversation now (bind it to a keyboard shortcut)")
    sub.add_parser("listen", help="listen now without the wake word (push-to-talk; bind it to a shortcut)")
    p = sub.add_parser("type", help="type a request to Batsy, as if you'd said it (bind it to a shortcut)")
    p.add_argument("text", nargs="*", help="the request; without it a small text box opens")
    sub.add_parser("usage", help="show token usage")
    p = sub.add_parser("speed", help="how fast Batsy answers, per route, and where Claude's tokens go")
    p.add_argument("--days", type=int, default=7)
    sub.add_parser("spotify-login", help="connect your Spotify account")
    p = sub.add_parser("skills", help="list (or --forget) skills Batsy learned")
    p.add_argument("--forget", metavar="NAME")
    p = sub.add_parser("vocab", help="list (or --forget) the phrases Batsy knows for showing things")
    p.add_argument("--forget", metavar="PHRASE")
    p = sub.add_parser("projects", help="your tracked projects; --scan GitHub + folders, --find TEXT, --update NAME")
    p.add_argument("--scan", action="store_true", help="rebuild the index of your GitHub repos and project folders")
    p.add_argument("--find", metavar="TEXT", help="which project a description matches")
    p.add_argument("--update", metavar="NAME", help="what's happened on a project this week")
    p = sub.add_parser("vault", help="your brain (Obsidian vault): seed | search WORDS | daily [DATE] | weekly [DATE] | "
                                     "sync | open")
    p.add_argument("action", nargs="?", default="info")
    p.add_argument("text", nargs="*")
    args = parser.parse_args()

    cfg = Config.load()
    _setup_logging(args.verbose or args.cmd in (None, "run") and sys.stderr.isatty())
    {"run": cmd_run, None: cmd_run, "chat": cmd_chat, "ask": cmd_ask,
     "doctor": cmd_doctor, "reset": cmd_reset, "usage": cmd_usage, "speed": cmd_speed,
     "spotify-login": cmd_spotify_login, "vocab": cmd_vocab, "skills": cmd_skills,
     "projects": cmd_projects, "vault": cmd_vault, "stop": cmd_stop, "listen": cmd_listen, "type": cmd_type}[args.cmd](cfg, args)
