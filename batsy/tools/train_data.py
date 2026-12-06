"""Training data for Batsy's own offline model: every real thing Jonathan said, with the reply Batsy SHOULD have given.

    python -m batsy.tools.train_data [--limit N] [--out FILE]

For each past exchange (voice, phone, typed; not Batsy's own announcements), it rebuilds what Batsy could know at
that moment (the time, the talk just before, related older conversations: only from before it, nothing from later),
then a teacher model (Claude Sonnet on the subscription, 15 at a time; or Groq) writes the right reply in Batsy's persona: a real answer, PASS for commands (Batsy's own
handlers do those) and for overheard talk, and no invented facts. The old replies (often the 3B model's mistakes)
are never used as answers.

Output: chat JSONL for the Colab notebook (notebooks/batsy_finetune.ipynb), one {"messages": [...]} per line, with
the SHORT system prompt the trained model is run with (it learns the persona, so the HP reads fewer words).
Resumable: ids already done are skipped. Paced to leave the live conversation model its tokens.
"""
import argparse
import datetime as dt
import json
import logging
import re
import sys
import time
from pathlib import Path

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.train_data")
OUT = DATA_DIR / "training" / "batsy_chat.jsonl"
TEACHER = "openai/gpt-oss-120b"  # (--teacher groq: free, but only ~100 examples a day per model)
PACE = 25.0  # seconds between requests (~2,500 tokens each with its thinking: under its 8,000 a minute)

SHORT_SYSTEM = ("You are Batsy, Jonathan's personal AI (like Jarvis): warm, sharp, a little dry. Talk like a person, "
                "out loud, in one to three short sentences. Use only what you know from the conversation and the "
                "notes given; never invent facts. For anything you'd have to operate or look up live, or words not "
                "meant for you, reply only: PASS.")

TEACH = """You are writing training data for Batsy, a voice assistant. Below is the exact situation Batsy was in. \
Write the reply Batsy SHOULD give, following its persona:

{persona}

Rules for this data:
- If he asks Batsy to do, open, play, print, slice, send, move, turn on/off, remind, track, note or change anything, \
or wants anything live or current (this laptop's temperature, CPU, battery; the weather; news; prices; his files, \
screen or camera; "look at this"; the printer's state right now), the reply is exactly: PASS. That holds even if an \
older number appears in the conversation: live readings come from Batsy's tools, never from memory.
- If the words are garbled, half a sentence, or clearly talk to someone else ("they got this", "some people need \
to", a remark with no question for Batsy), the reply is exactly: PASS
- Otherwise answer him like Batsy would, using ONLY the time, the conversation and the notes given. If they don't \
have what he asks about, say so lightly; never make up facts about his life.
- Spoken style: no markdown, no lists, no emoji, usually 1-3 short sentences.
Reply with only Batsy's reply."""


def _rows(store, limit: int | None):
    q = ("SELECT * FROM exchanges WHERE source IN ('voice','phone','typed') "
         "AND length(user) - length(replace(user, ' ', '')) >= 2 ORDER BY id")
    rows = store.db.execute(q).fetchall()
    return rows[:limit] if limit else rows


def _situation(store, r) -> tuple[list[dict], str]:
    """(history messages, user content) as Batsy would have had them then: nothing from after this exchange."""
    before = store.db.execute("SELECT * FROM exchanges WHERE id < ? AND t > ? AND source != 'alert' "
                              "ORDER BY id DESC LIMIT 4", (r["id"], r["t"] - 3 * 3600)).fetchall()
    hist = []
    for x in reversed(before):
        if x["user"] and x["reply"]:
            hist += [{"role": "user", "content": x["user"][:300]}, {"role": "assistant", "content": x["reply"][:300]}]
    near = {x["id"] for x in before}
    old = [x for x in store.search_exchanges(r["user"], 12, r["id"]) if x["id"] not in near and x["source"] != "alert"
           and len(x["user"].split()) >= 3][:5]
    notes = "\n".join(f"- {dt.datetime.fromtimestamp(x['t']):%a %d %b}: he said \"{x['user'][:160]}\" | Batsy said "
                      f"\"{x['reply'][:160]}\"" for x in sorted(old, key=lambda x: x["t"]))
    when = dt.datetime.fromtimestamp(r["t"]).strftime("%a %d %b %Y, %I:%M %p")
    user = f"[It's {when}]\n" + (f"[From earlier conversations]\n{notes}\n\n" if notes else "") + r["user"]
    return hist, user


def _teach(persona: str, hist: list[dict], user: str) -> str:
    from batsy import groq

    ctx = "\n".join(f"{'Jonathan' if m['role'] == 'user' else 'Batsy'}: {m['content']}" for m in hist)
    msgs = [{"role": "system", "content": TEACH.format(persona=persona)},
            {"role": "user", "content": (f"The conversation just before:\n{ctx}\n\n" if ctx else "") + f"Now:\n{user}"}]
    # only the teacher (no falling back onto the model the live conversation uses); no hurry, so it thinks
    return "".join(groq._stream_one(msgs, 2000, TEACHER, "medium")).strip()


BATCH = """{teach}

Below are {n} separate situations (each on its own: they don't share a conversation). For each, write Batsy's \
reply. Answer with ONLY a JSON array, one object per situation, in order: [{{"n": 1, "reply": "..."}}, ...]

{items}"""


def _teach_claude(persona: str, batch: list[tuple[list[dict], str]]) -> list[str | None]:
    """Claude (the subscription, Sonnet) writes the replies for a batch of situations at once: far more per call
    than Groq's free daily allowance, and a stronger teacher."""
    from batsy import claude_code

    items = []
    for i, (hist, user) in enumerate(batch, 1):
        ctx = "\n".join(f"{'Jonathan' if m['role'] == 'user' else 'Batsy'}: {m['content']}" for m in hist)
        items.append(f"=== Situation {i} ===\n" + (f"The conversation just before:\n{ctx}\n\n" if ctx else "")
                     + f"Now:\n{user}")
    prompt = BATCH.format(teach=TEACH.format(persona=persona).replace("Reply with only Batsy's reply.", ""),
                          n=len(batch), items="\n\n".join(items))
    out = claude_code.run(prompt, "training data", timeout=600, force=True,
                          args=["--model", "sonnet", "--allowedTools", ""])
    try:
        got = json.loads(re.search(r"\[.*\]", out, re.S).group(0))
    except (AttributeError, ValueError):
        log.warning("claude: no JSON (%s)", out[:200])
        return [None] * len(batch)
    by = {int(x.get("n", 0)): str(x.get("reply") or "").strip() for x in got if isinstance(x, dict)}
    return [by.get(i) for i in range(1, len(batch) + 1)]


THEMES = ["small talk and how his day is going", "his projects (the photo cube, the camera mount, Batsy itself)",
          "3D printing advice and why a print failed", "electronics and wiring questions", "college, exams, hackathons",
          "follow-up questions that only make sense with the conversation before",
          "asking about something from days ago (answer from the earlier-conversations notes)",
          "questions whose answer is NOT in what Batsy knows (it says so lightly, never invents)",
          "general knowledge and explanations", "cooking, food, sleep, plans for the evening",
          "him venting or tired, and Batsy being a good friend", "quick maths and conversions",
          "opinions and decisions (Batsy picks one and says why)", "coding and debugging talk",
          "mixed: a chat question with a filler word or slight mishearing"]

SYNTH = """{teach}

Write {n} NEW, realistic training examples of Jonathan talking to Batsy, on this theme: {theme}.
Ground them in his real life (below), with varied times of day, moods and wording, like real speech (sometimes \
lowercase, filler words, slight mishearings). Mix single questions with short conversations (1-3 earlier turns).
Give Batsy the information it would have: add "[It's <day, date, time>]" at the start of his message, and when \
useful a "[What you know right now]" block (printer, projects, deadlines, to-dos) and/or a "[From earlier \
conversations]" block with dated notes, in the same style as below. Batsy's reply must follow the persona and use \
ONLY what's given; no PASS in these (they're all things Batsy should answer itself).

His real life right now (use it, invent consistent details for other days):
{world}

Answer with ONLY a JSON array: [{{"history": [{{"role": "user"|"assistant", "content": "..."}}], "user": "...", \
"reply": "..."}}, ...]"""


def synthetic(persona: str, world: str, n: int, per: int = 15):
    """Made-up but realistic conversations (Claude writes them): the real history is mostly commands."""
    from batsy import claude_code

    out = []
    for k in range(0, n, per):
        theme = THEMES[(k // per) % len(THEMES)]
        prompt = SYNTH.format(teach=TEACH.format(persona=persona).replace("Reply with only Batsy's reply.", ""),
                              n=min(per, n - k), theme=theme, world=world)
        raw = claude_code.run(prompt, "training data (synthetic)", timeout=600, force=True,
                              args=["--model", "sonnet", "--allowedTools", ""])
        try:
            got = json.loads(re.search(r"\[.*\]", raw, re.S).group(0))
        except (AttributeError, ValueError):
            log.warning("synthetic: no JSON (%s)", raw[:200])
            continue
        for x in got:
            if isinstance(x, dict) and x.get("user") and x.get("reply") and "PASS" not in x["reply"]:
                hist = [m for m in x.get("history") or [] if m.get("role") in ("user", "assistant") and m.get("content")]
                out.append({"id": f"synth-{k}-{len(out)}", "messages": [{"role": "system", "content": SHORT_SYSTEM},
                            *hist, {"role": "user", "content": x["user"]}, {"role": "assistant", "content": x["reply"]}]})
        log.info("synthetic: %d (%s)", len(out), theme)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--teacher", choices=["claude", "groq"], default="claude")
    ap.add_argument("--batch", type=int, default=15)
    ap.add_argument("--synthetic", type=int, default=0, help="add this many made-up conversations (then stop)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    from batsy.config import Config
    from batsy.local_brain import who
    from batsy.memory_store import get_store
    from batsy.persona import PERSONA

    Config.load()  # (the Groq key from ~/.config/batsy/env)
    persona = PERSONA.format(**who(Config.load()))
    store = get_store()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if a.out.exists():
        done = {json.loads(line)["id"] for line in a.out.read_text().splitlines() if line.strip()}
    rows = [r for r in _rows(store, a.limit) if r["id"] not in done]
    log.info("%d to do (%d already done) -> %s", len(rows), len(done), a.out)
    kept = passed = 0

    def write(f, r, hist, user, reply):
        nonlocal kept, passed
        reply = re.sub(r"^\s*(?:Batsy:\s*)", "", reply or "").strip().strip('"')
        if not reply:
            return
        if reply.upper().startswith("PASS"):
            reply, passed = "PASS", passed + 1
        f.write(json.dumps({"id": r["id"], "messages": [{"role": "system", "content": SHORT_SYSTEM}, *hist,
                                                        {"role": "user", "content": user},
                                                        {"role": "assistant", "content": reply}]}) + "\n")
        f.flush()
        kept += 1

    if a.synthetic:
        from batsy import context

        class _App:  # (no running Batsy here: what the files say)
            printer3d = slice_last = None

        rows = synthetic(persona, context.full(_App()), a.synthetic)
        with open(a.out.with_name("batsy_synthetic.jsonl"), "a") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        log.info("wrote %d made-up conversations", len(rows))
        return
    if a.teacher == "claude":
        with open(a.out, "a") as f:
            for k in range(0, len(rows), a.batch):
                chunk = rows[k:k + a.batch]
                sit = [_situation(store, r) for r in chunk]
                for r, (hist, user), reply in zip(chunk, sit, _teach_claude(persona, sit)):
                    write(f, r, hist, user, reply)
                log.info("%d/%d (%d written, %d PASS)", min(k + a.batch, len(rows)), len(rows), kept, passed)
        return
    with open(a.out, "a") as f:
        for i, r in enumerate(rows, 1):
            hist, user = _situation(store, r)
            t0 = time.time()
            try:
                reply = _teach(persona, hist, user)
            except Exception as e:
                log.warning("#%d: %s; waiting a minute", r["id"], e)
                time.sleep(60)
                continue
            reply = re.sub(r"^\s*(?:Batsy:\s*)", "", reply).strip().strip('"')
            if not reply:
                continue
            if reply.upper().startswith("PASS"):
                reply, passed = "PASS", passed + 1
            f.write(json.dumps({"id": r["id"], "messages": [{"role": "system", "content": SHORT_SYSTEM}, *hist,
                                                            {"role": "user", "content": user},
                                                            {"role": "assistant", "content": reply}]}) + "\n")
            f.flush()
            kept += 1
            if i % 25 == 0 or i == len(rows):
                log.info("%d/%d (%d written, %d PASS)", i, len(rows), kept, passed)
            time.sleep(max(0.0, PACE - (time.time() - t0)))


if __name__ == "__main__":
    sys.exit(main())
