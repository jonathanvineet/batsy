"""Every Claude Code (Pro plan) call goes through here: exact token accounting, Batsy's own budgets, and the
"running agents" list.

Pro's real limits aren't available outside the official app, so Batsy keeps its own: a session budget over a
rolling 5-hour window (like Pro's) and a weekly budget (calendar week). Near a limit it warns once; at the limit
it refuses and Batsy answers with the local brain until the window resets (unless forced).
"""
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from batsy import activity
from batsy.config import DATA_DIR, WORKSPACE

log = logging.getLogger("batsy.claude")
USAGE_FILE = DATA_DIR / "usage.jsonl"
LIMITS_FILE = DATA_DIR / "claude_limits.json"
_warned: set[str] = set()
_lock = threading.Lock()
announce = None  # set by the app: speak a warning
CFG = None       # set by the app


def executable() -> str | None:
    """Find Claude Code even when a desktop session omits ~/.local/bin from PATH."""
    return shutil.which("claude") or (str(Path.home() / ".local" / "bin" / "claude")
                                      if (Path.home() / ".local" / "bin" / "claude").exists() else None)


def limits(cfg) -> dict:
    lim = dict(cfg.get("claude_budget"))
    if LIMITS_FILE.exists():
        try:
            lim.update(json.loads(LIMITS_FILE.read_text()))
        except ValueError:
            pass
    return lim


def set_limit(which: str, tokens: int) -> None:
    data = json.loads(LIMITS_FILE.read_text()) if LIMITS_FILE.exists() else {}
    data[f"{which}_tokens"] = int(tokens)
    LIMITS_FILE.write_text(json.dumps(data))


def _rows() -> list[dict]:
    if not USAGE_FILE.exists():
        return []
    out = []
    for line in USAGE_FILE.read_text().splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("model", "").startswith("claude-code"):
            out.append(r)
    return out


def _tokens(r: dict) -> int:
    # cache reads cost the plan about a tenth of fresh input: counting them in full made Batsy say 92% when the
    # real figure was 3%
    return r["in"] + r["out"] + r["cache_write"] + r["cache_read"] // 10


def budget(cfg) -> dict:
    """{session: {used, limit, resets_at, pct}, week: {...}}"""
    lim = limits(cfg)
    rows = _rows()
    now = time.time()
    hours = lim["session_hours"] * 3600
    # Pro-style session: starts with the first request after the previous window ended
    start = None
    for r in rows:
        if start is None or r["t"] >= start + hours:
            start = r["t"]
    if start is None or now >= start + hours:
        s_used, s_reset = 0, None
    else:
        s_used, s_reset = sum(_tokens(r) for r in rows if r["t"] >= start), start + hours
    lt = time.localtime(now)
    week_start = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - lt.tm_wday, 0, 0, 0, 0, 0, -1))
    w_used = sum(_tokens(r) for r in rows if r["t"] >= week_start)

    def pack(used, limit, reset):
        return {"used": used, "limit": limit, "resets_at": reset,
                "pct": round(100 * used / limit, 1) if limit else None}

    return {"session": pack(s_used, lim["session_tokens"], s_reset),
            "week": pack(w_used, lim["weekly_tokens"], week_start + 7 * 86400),
            "requests_week": sum(1 for r in rows if r["t"] >= week_start)}


def calibrate(cfg, session_pct: float | None, week_pct: float | None) -> str:
    """You read the real numbers off claude.ai ("session 23%, week 3%"): the limits are set so Batsy's count matches
    them (Batsy only sees its own use of Claude, so check again now and then)."""
    b = budget(cfg)
    said = []
    for key, pct, name in (("session", session_pct, "session"), ("week", week_pct, "weekly")):
        if pct is None:
            continue
        used = b[key]["used"]
        if used and pct > 0:
            set_limit(name, int(used / (pct / 100)))
            said.append(f"{key} {pct:g} percent")
        else:
            said.append(f"{key} {pct:g} percent (I haven't used Claude in this {key} yet, so I'll check it then)")
    return "Got it: " + " and ".join(said) + ". My numbers match yours now." if said else ""


def over_budget(cfg) -> str | None:
    """A sentence explaining why Claude is off limits right now, or None."""
    b = budget(cfg)
    for key, label in (("session", "this session's"), ("week", "this week's")):
        x = b[key]
        if x["limit"] and x["used"] >= x["limit"]:
            when = time.strftime("%-I:%M %p" if key == "session" else "%A", time.localtime(x["resets_at"]))
            return f"I've used {label} Claude budget, so I'll handle things myself until {when}."
    return None


def _warn(cfg) -> None:
    b = budget(cfg)
    warn_at = limits(cfg)["warn_at"]
    for key in ("session", "week"):
        x = b[key]
        tag = f"{key}-{x['resets_at']}"
        if x["limit"] and x["used"] >= warn_at * x["limit"] and tag not in _warned and announce:
            _warned.add(tag)
            announce(f"Heads up: {x['pct']:.0f} percent of your {key} Claude budget is used.")


def settings() -> str:
    """Claude Code settings for every Batsy call: a guard that voice-confirms risky shell commands."""
    guard = f"{shlex.quote(sys.executable)} -m batsy.guard"
    return json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": guard,
                                                                                 "timeout": 120}]}]},
                       # commits and PRs are Jonathan's: no "Co-Authored-By: Claude" / "Generated with Claude Code"
                       "includeCoAuthoredBy": False, "attribution": {"commit": "", "pr": ""}})


_running: dict[subprocess.Popen, str] = {}  # live `claude` processes -> the thread that started them


def _start(argv, cwd, env) -> subprocess.Popen:
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True)  # its own process group: cancelling also stops its tools
    with _lock:
        _running[proc] = threading.current_thread().name
    return proc


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, 9)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def busy(thread: str = "turn") -> bool:
    """Is Claude working on something for this thread right now?"""
    with _lock:
        return any(t == thread and p.poll() is None for p, t in _running.items())


def cancel(thread: str = "turn") -> int:
    """Stop the Claude Code runs started by a voice turn (you said "stop", pressed "~" or closed the screen).
    Background work (learning skills, picking pictures) carries on. Returns how many were stopped."""
    with _lock:
        procs = [p for p, t in _running.items() if t == thread and p.poll() is None]
    for p in procs:
        _kill(p)
    if procs:
        log.info("cancelled %d Claude Code run(s)", len(procs))
    return len(procs)


def _tool_step(name: str, inp: dict) -> str:
    """'Bash {command: "batsy print slice dice.stl --copies 5 --size 41"}' -> 'Slicing: dice.stl --copies 5 --size 41'."""
    import os.path

    if name == "Bash":
        cmd = re.sub(r"\s+", " ", str(inp.get("command", ""))).strip()
        for pre, say in (("batsy print slice", "Slicing:"), ("batsy print info", "Looking at the printer and models"),
                         ("batsy 3d", "3D viewer:"), ("batsy doc", "Document:"), ("git ", "git:")):
            if cmd.startswith(pre):
                rest = cmd[len(pre):].strip()
                return f"{say} {rest}"[:90] if say.endswith(":") else say
        return ("Running: " + (inp.get("description") or cmd))[:90]
    if name in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"):
        f = os.path.basename(str(inp.get("file_path") or inp.get("notebook_path") or ""))
        return {"Read": "Reading", "Write": "Writing"}.get(name, "Editing") + (f" {f}" if f else "")
    if name in ("Grep", "Glob"):
        return f"Searching files for {str(inp.get('pattern', ''))[:50]}"
    if name == "WebSearch":
        return f"Searching the web: {str(inp.get('query', ''))[:60]}"
    if name == "WebFetch":
        return f"Reading {str(inp.get('url', ''))[:60]}"
    if name == "TodoWrite":
        return "Planning the steps"
    return f"Using {name}"


def _stream(exe, prompt, args, cwd, timeout, env, on_text) -> dict | str:
    """Stream-json mode: text deltas go to on_text as they arrive; returns the final result object."""
    proc = _start([exe, "-p", prompt, "--output-format", "stream-json", "--verbose",
                   "--include-partial-messages", "--settings", settings(), *(args or [])], cwd, env)
    killer = threading.Timer(timeout, _kill, args=(proc,))
    killer.start()
    result, turn_text = None, False
    try:
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "assistant":  # each tool Claude uses: the job's current step in the side tab
                for block in (ev.get("message") or {}).get("content") or []:
                    if block.get("type") == "tool_use":
                        activity.step(_tool_step(block.get("name", ""), block.get("input") or {}))
            if ev.get("type") == "stream_event":
                e = ev.get("event", {})
                if e.get("type") == "content_block_delta" and e.get("delta", {}).get("type") == "text_delta":
                    on_text(e["delta"]["text"])
                    turn_text = True
                elif e.get("type") == "message_stop" and turn_text:
                    on_text("\n")  # end of a turn: let a sentence without a full stop be spoken
                    turn_text = False
            elif ev.get("type") == "result":
                result = ev
        proc.wait()
    finally:
        killer.cancel()
        with _lock:
            _running.pop(proc, None)
    if result is None:
        return "That took too long." if proc.returncode in (-9, 137) else \
            (proc.stderr.read().strip()[-300:] or "Claude didn't answer.")
    return result


LIMIT = re.compile(r"hit your (?:session |usage |weekly )?limit|usage limit reached|limit reached", re.I)


def limited(text: str) -> bool:
    """Is this Claude's out-of-credits reply (not an answer)?"""
    return bool(text) and text.startswith("Claude is out of credits")


def _limit_text(raw: str) -> str:
    m = re.search(r"resets (?:at )?([0-9:apm ]+)", raw, re.I)
    return "Claude is out of credits" + (f" until {m.group(1).strip()}." if m else " for now.")


def run(prompt: str, label: str, args: list[str] | None = None, cwd=WORKSPACE, timeout: int = 300,
        force: bool = False, cfg=None, on_text=None) -> str:
    """Run `claude -p` and return its text answer. Logs exact usage and respects budgets.
    on_text(chunk) gets the answer as Claude writes it, so Batsy can start speaking at the first sentence."""
    cfg = cfg or CFG
    exe = executable()
    if not exe:
        return "Claude Code isn't installed. Run: npm install -g @anthropic-ai/claude-code, then claude to log in."
    if not force and cfg is not None:
        why = over_budget(cfg)
        if why:
            return why
    env = dict(os.environ, PATH=f"{os.path.dirname(sys.executable)}:{os.path.expanduser('~/.local/bin')}:"
                                f"{os.environ.get('PATH', '')}")
    with activity.agent(label) as job:
        job.step("Thinking")
        if True:  # always streamed: each step it takes shows in the side tab (the answer is the same)
            data = _stream(exe, prompt, args, cwd, timeout, env, on_text or (lambda _t: None))
            if isinstance(data, str):
                return data
        else:
            proc = _start([exe, "-p", prompt, "--output-format", "json", "--settings", settings(), *(args or [])],
                          cwd, env)
            try:
                out, err = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill(proc)
                proc.communicate()
                return "That took too long."
            finally:
                with _lock:
                    _running.pop(proc, None)
            try:
                data = json.loads(out)
            except ValueError:
                raw = out.strip() or err.strip() or "Claude didn't answer."
                return _limit_text(raw) if LIMIT.search(raw[:300]) else raw[:3000]
    u = data.get("usage") or {}
    row = {"t": int(time.time()), "model": "claude-code", "label": label,
           "in": int(u.get("input_tokens", 0)), "out": int(u.get("output_tokens", 0)),
           "cache_read": int(u.get("cache_read_input_tokens", 0)),
           "cache_write": int(u.get("cache_creation_input_tokens", 0)),
           "secs": round(data.get("duration_ms", 0) / 1000, 1), "turns": data.get("num_turns")}
    with _lock, open(USAGE_FILE, "a") as f:
        f.write(json.dumps(row) + "\n")
    log.info("claude-code %s: %s", label, row)
    if cfg is not None:
        _warn(cfg)
    res = str(data.get("result") or "").strip()
    if LIMIT.search(res[:300]) and (data.get("is_error") or not row["out"]):
        return _limit_text(res)  # "You've hit your session limit · resets 8pm": not an answer to speak as one
    return res or "Claude didn't answer."
