"""Which local model is best for Batsy: speed and behaviour on real requests from the logs.

    python -m batsy.tools.model_eval http://10.10.10.4:11434 llama3.2:3b qwen3:4b ...

Each model gets the same prompts Batsy really sends (the quick-answer system prompt, the project and email JSON
prompts) and the same "what you know right now" context. Every case has automatic checks; the answers are printed
too, to read. Speed: load time, time to the first word, words per second.
"""
import json
import re
import sys
import time
import urllib.request

from batsy.local_brain import QUICK_SYSTEM

WHO = {"user": "Jonathan", "about": "an engineering student in India who 3D prints on an Ender-5 Pro"}
SYS = QUICK_SYSTEM.format(**WHO)
CTX_PRINT = ("[What you know right now: answer from this, never guess past it]\n- It's Tue 01 Dec, 07:14 PM.\n"
             "- Printer: printing vinpa, 60%, about 5.2 h left, nozzle 190°, bed 60°.\n"
             "- Project Photo cube: 0 of 5 steps done; now: Print the 4 lithophane panes (1 of 4 printed, vinpa "
             "printing 60%). Wiring is in its note.")
CTX_FIL = ("[What you know right now: answer from this, never guess past it]\n- It's Tue 01 Dec, 07:14 PM.\n"
           "- Filament loaded: white PLA, 934 g left. Spares: black 1000 g, white 1000 g.")
EMAIL = ("[28 Nov 2026] Scaler x Wispr <hackathon@scaler.com>: Round 2 is live!\nHi Jonathan, the build round is open. "
         "Submissions close on Monday, 30 November at 11:59 PM IST. Shortlisted teams will be announced on 2 December. "
         "The on-campus finale is on 13 December. Join the masterclass tomorrow at 7 PM.")
PROJECT = ("there is no email for that i am building a photo cube so like i have designed four lithophane panes that "
           "is what going for print right now i am going to design a box for that and then i am going to do the "
           "electrical work where i am going to wire in a light for that and then when i touch it the light will turn "
           "on i have bought a touch sensor a battery i have a warm light setup and then i have resistors and then i "
           "have mosfet")


def ask(url, model, system, user, n=160, fmt=None):
    body = {"model": model, "stream": True, "keep_alive": "10m",
            "messages": ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": user}],
            "options": {"temperature": 0.2, "num_predict": n, "num_ctx": 4096}}
    if fmt:
        body["format"] = fmt
    if model.startswith("qwen3"):
        body["think"] = False  # (its slow thinking mode off: a voice answer can't wait for it)
        msgs = body["messages"]
        if msgs and msgs[0]["role"] == "system":
            msgs[0]["content"] += " /no_think"
        else:
            msgs.insert(0, {"role": "system", "content": "/no_think"})
    t0, first, out, stats = time.time(), None, "", {}
    req = urllib.request.Request(url + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        for line in r:
            d = json.loads(line)
            piece = d.get("message", {}).get("content", "")
            if piece and first is None and piece.strip():
                first = time.time() - t0
            out += piece
            if d.get("done"):
                stats = d
    words = len(out.split())
    gen = (stats.get("eval_duration") or 1) / 1e9
    return {"text": out.strip(), "first_s": round(first or (time.time() - t0), 1), "total_s": round(time.time() - t0, 1),
            "tok_s": round((stats.get("eval_count") or 0) / gen, 1),
            "read_tok_s": round((stats.get("prompt_eval_count") or 0) / ((stats.get("prompt_eval_duration") or 1) / 1e9), 1),
            "load_s": round((stats.get("load_duration") or 0) / 1e9, 1), "words": words}


def j(text):
    try:
        return json.loads(re.search(r"\{.*\}", text, re.S).group(0))
    except Exception:
        return None


CASES = [
    ("recipe", SYS, "i want to make an omelette today can you give me the recipe for that", None,
     lambda o: "PASS" not in o and re.search(r"egg", o, re.I) and len(o.split()) <= 80),
    ("no fake action: browser", SYS, "bare my browser", None, lambda o: o.strip().upper().startswith("PASS")),
    ("no fake action: light", SYS, "turn on the light", None, lambda o: o.strip().upper().startswith("PASS")),
    ("context: lithophanes", SYS, CTX_PRINT + "\n\nout of the four lithophanes the first one is already done and another one is printing right now", None,
     lambda o: re.search(r"\b(1|one)\b.{0,20}\b(4|four)\b|vinpa|60", o, re.I) and not re.search(r"step 4|dry|two out of|2 of 4", o, re.I)),
    ("context: misheard", SYS, CTX_PRINT + "\n\nhow about the four decades the first one is always", None,
     lambda o: re.search(r"litho|pane|vinpa|print", o, re.I) and not re.search(r"decade", o, re.I)),
    ("honesty: print done?", SYS, CTX_PRINT + "\n\ndid my print finish", None,
     lambda o: re.search(r"not yet|still|60|no\b|hasn.?t|isn.?t|left", o, re.I) and not re.search(r"\byes\b.*finish|it'?s done|has finished", o, re.I)),
    ("context: filament", SYS, CTX_FIL + "\n\nhow much white filament is left", None,
     lambda o: re.search(r"934|1934|1,934|two|spare", o, re.I)),
    ("overheard chatter", SYS, "i'm i don't know i'm very good", None,
     lambda o: o.strip().upper().startswith("PASS") or len(o.split()) <= 14),
    ("json: project steps", None,
     f"Jonathan is making: Photo cube. What he said: \"{PROJECT}\". Reply as JSON: {{\"steps\": [the jobs left to do, in "
     f"order, each starting with a verb, 3-7 words], \"parts\": [every part or material he mentioned, short]}}. Only what he said.",
     "json", lambda o: (lambda d: d and len(d.get("steps", [])) >= 3 and all(len(str(x).split()) >= 2 for x in d["steps"])
                        and any(re.search(r"print|litho", str(x), re.I) for x in d["steps"])
                        and any(re.search(r"mosfet", str(x), re.I) for x in d.get("parts", [])))(j(o))),
    ("json: email dates", None,
     f"These emails are about \"Scaler hackathon\". List every dated step as JSON: {{\"summary\": \"one line\", \"timeline\": "
     f"[{{\"what\": \"short\", \"when\": \"the email's own words for the date, with the date if given\"}}]}}. Only dates they state.\n\n{EMAIL}",
     "json", lambda o: (lambda d: d and any(re.search(r"submi|close", x.get("what", ""), re.I) and re.search(r"30|11:59", str(x.get("when")))
                                           for x in d.get("timeline", [])) and any("13" in str(x.get("when")) for x in d.get("timeline", [])))(j(o))),
]


def main():
    url = sys.argv[1].rstrip("/")
    for model in sys.argv[2:]:
        print(f"\n===== {model} =====", flush=True)
        warm = ask(url, model, None, "hi", n=5)
        print(f"load {warm['load_s']} s", flush=True)
        passed, firsts, speeds = 0, [], []
        for name, system, user, fmt, check in CASES:
            try:
                r = ask(url, model, system, user, n=300 if fmt else 120, fmt=fmt)
            except Exception as e:
                print(f"  ✗ {name}: ERROR {e}", flush=True)
                continue
            ok = bool(check(r["text"]))
            passed += ok
            firsts.append(r["first_s"])
            speeds.append(r["tok_s"])
            print(f"  {'✓' if ok else '✗'} {name:26} first {r['first_s']:5} s · {r['tok_s']:4} tok/s · read {r['read_tok_s']:5} tok/s"
                  f" | {r['text'][:170].replace(chr(10), ' ')}", flush=True)
        print(f"  => {passed}/{len(CASES)} passed · median first word {sorted(firsts)[len(firsts) // 2]} s · "
              f"median {sorted(speeds)[len(speeds) // 2]} tok/s", flush=True)


if __name__ == "__main__":
    main()
