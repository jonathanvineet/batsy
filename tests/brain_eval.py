"""Replay real requests against the cortex, side effects stubbed, and score it.

    python tests/brain_eval.py [--model openai/gpt-oss-120b] [--only id,id] [-v]

Each case in brain_cases.json says what a good brain does for what Jonathan really said: which tool (and with what
arguments), which tools it must NOT use (Claude is the expert for new things only), what the answer must or must not
say (facts from the world block; no "done" without a tool that did it). Tools that change things return a canned
receipt; read-only tools read the real data. Needs GROQ_API_KEY (Batsy's own).
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    if a.model:
        os.environ["BATSY_CORTEX_MODEL"] = a.model
    from batsy.config import Config

    cfg = Config.load()
    for line in (Path.home() / ".config/batsy/env").read_text().splitlines() if (Path.home() / ".config/batsy/env").exists() else []:
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip().removeprefix("export "), v.strip().strip('"'))
    from batsy import cortex, cortex_tools as T, groq, persona

    if a.model:  # only this model (its own quota), and paced under its 8k tokens a minute: never the one a live call uses
        groq.MODELS[:] = [a.model]
        real_chat, last = groq.chat, [0.0]

        def paced(*x, **k):
            time.sleep(max(0.0, 24 - (time.time() - last[0])))
            try:
                return real_chat(*x, **k)
            finally:
                last[0] = time.time()

        groq.chat = paced

    if not groq.ready():
        print("GROQ_API_KEY isn't set (see ~/.config/batsy)."); return 2
    persona.history = lambda *x, **k: []          # a clean slate: no leftovers from today's real talk
    real_run, calls = T.run, []

    def run(app, name, args):
        t = T.TOOLS.get(name)
        calls.append((name, args))
        if t and t.acts and not (name == "printer" and (args or {}).get("action") == "status"):
            return CASE.get("receipts", {}).get(name, f"ok: {name} done."), not CASE.get("receipts", {}).get(name, "").startswith(("No ", "Couldn't"))
        return real_run(app, name, args)

    T.run = run
    cases = json.loads((Path(__file__).parent / "brain_cases.json").read_text())
    if a.only:
        cases = [c for c in cases if c["id"] in a.only.split(",")]

    class App:
        pass

    app = App()
    app.cfg, app.presence, app.cockpit, app.last_file, app._turn_source = cfg, None, None, None, "voice"
    app.last_call, app.printer3d, app.slice_last = {"name": "Karan", "num": "+916382592395"}, None, None
    global CASE
    passed, rows = 0, []
    t0 = time.time()
    for CASE in cases:
        calls.clear()
        app._focus = None
        try:
            from batsy import context_words

            out = cortex.think(app, context_words.correct(CASE["say"]), source="voice")  # (as STT hands it over)
        except Exception as e:
            out = {"text": f"EXCEPTION {e}", "tools": [], "spoke": False}
        if out is None:
            rows.append((CASE["id"], False, "no answer (Groq down or rate-limited)", ""))
            print(f"FAIL {CASE['id']:22} no answer (Groq down or rate-limited)")
            continue
        text, names = out["text"], [c[0] for c in calls]
        e, why = CASE["expect"], []
        if e.get("no_tools") and names:
            why.append(f"used tools {names}")
        if e.get("tools_any") and not set(e["tools_any"]) & set(names):
            why.append(f"wanted one of {e['tools_any']}, got {names}")
        for n in e.get("tools_none", []):
            if n in names:
                why.append(f"must not use {n}")
        for tname, want in e.get("args", {}).items():
            got = [c[1] for c in calls if c[0] == tname]
            for k, rx in want.items():
                if got and not any(re.search(rx, str(g.get(k, ""))) for g in got):
                    why.append(f"{tname}.{k}={[g.get(k) for g in got]} !~ {rx}")
        if e.get("text_has") and not re.search(e["text_has"], text, re.I):
            why.append(f"answer lacks /{e['text_has']}/")
        if e.get("text_not") and re.search(e["text_not"], text, re.I):
            why.append(f"answer has /{e['text_not']}/")
        ok = not why
        passed += ok
        rows.append((CASE["id"], ok, "; ".join(why), f"{names} | {text[:110]}"))
        print(f"{'PASS' if ok else 'FAIL'} {CASE['id']:22} {'; '.join(why)}" + (f"\n      {names} | {text[:140]}" if a.v or not ok else ""))
    print(f"\n{passed}/{len(cases)} passed in {time.time() - t0:.0f}s  (model: {os.environ.get('BATSY_CORTEX_MODEL') or 'default order'})")
    return 0 if passed == len(cases) else 1


CASE: dict = {}
if __name__ == "__main__":
    sys.exit(main())
