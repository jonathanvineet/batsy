"""Real phone calls from the Airtel SIM in the Android phone on the HP: Batsy talks and listens.

  "call me and ask if I'm coming home for dinner"   "call Rehaan and tell him the clamp is ready"   "call 98450 12345"

The phone dials over adb (USB on the HP); the call's audio is the HP's Bluetooth hands-free link to the phone
(~/batsy-phone/dial.sh there). The other person's voice streams here (pw-record over ssh), Batsy's speech
recogniser hears it, the chat model answers as Batsy with the call's purpose, and Jenny's voice is streamed back
into the call (pw-play over ssh). Half-duplex: while Batsy speaks it doesn't listen (no hearing itself).
After the call: what was said, summarised, and the transcript kept in DATA_DIR/calls/.
"""
import datetime as dt
import json
import queue
import logging
import re
import subprocess
import threading
import time

import numpy as np

from batsy.config import DATA_DIR

log = logging.getLogger("batsy.phonecall")
HOST = "jonathan@10.10.10.4"
SSH = ["ssh", "-o", "ConnectTimeout=5", "-o", "BatchMode=yes", "-o", "ControlMaster=auto",  # one connection, reused:
       "-o", "ControlPath=~/.ssh/cm-call-%r@%h", "-o", "ControlPersist=120"]                   # each turn ~0.2 s faster
ME = "8122714827"
RATE = 16000
FRAME = RATE // 50 * 2  # 20 ms of 16-bit mono
MAX_CALL = 300          # a call ends after 5 minutes whatever happens
FILLER = re.compile(r"^(?:(?:please|hey|so|now|then|ok|okay|no|yes|yeah|actually|go ahead and|and|"
                    r"(?:can|could|will|would) you|(?:i|we) (?:said|told you to|want you to|need you to|asked you to)|"
                    r"you (?:should|need to|have to|can))[ ,]+)+")
VERB = r"(?:call|phone|ring|dial|claude|cool|cold)"  # (heard: "Claude Rehaan" for "call Rehaan")
TIMEWORD = (r"(?:at|around|by|on|tomorrow|today|tonight|this|next|in the|monday|tuesday|wednesday|thursday|friday|saturday|"
            r"sunday|morning|afternoon|evening|night|noon|midnight|\d{1,2}(?::\d\d)?|am|pm|a m|p m|o'?clock)")
CALL = re.compile(rf"^(?P<lead>(?:{TIMEWORD}\b[ ,]*)*)\b(?P<verb>{VERB}) (?P<who>me|[a-z][a-z .'-]*?|[\d +-]{{7,}})"
                  r"(?: (?:on|at) (?P<num>[\d +-]{7,}))?(?P<mid>(?: (?:at|around|by|tomorrow|today|tonight|on|this|next|in the|"
                  r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?: [a-z0-9:.]+){0,4}?)*)?"
                  r"(?:,? (?:and|to) (?P<what>.+))?$")
_busy = threading.Lock()


def _ssh(cmd: str, timeout: float = 60, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([*SSH, HOST, cmd], capture_output=True, text=True, timeout=timeout, **kw)


def contact(name: str) -> tuple[str, str] | None:
    """'rehaan' -> ('Rehaan John', '+91…') from the phone's contacts."""
    cp = _ssh("adb shell content query --uri content://com.android.contacts/data/phones "
              "--projection display_name:data1", timeout=30)
    best = None
    for ln in cp.stdout.splitlines():
        m = re.search(r"display_name=(.*?), data1=(.*)$", ln)
        if not m:
            continue
        nm, num = m.group(1).strip(), re.sub(r"[^\d+]", "", m.group(2))
        if nm.lower() == name:
            return nm, num
        if not best and (nm.lower().startswith(name) or name in nm.lower().split()):
            best = (nm, num)
    return best


def _known(name: str) -> tuple[str, str] | None:
    """A person called before by number ("call Rehaan on 94983 55027"): the number's remembered, the name is enough."""
    try:
        for f in sorted((DATA_DIR / "calls").glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            d = json.loads(f.read_text())
            if (d.get("name") or "").lower().split(" ")[0] == name.lower().split(" ")[0] and d.get("number") \
                    and d["name"] != "Jonathan":
                return d["name"], d["number"]
    except (ValueError, OSError, KeyError):
        pass
    return None


def _dialable(num: str) -> str:
    """Indian numbers as the network wants them: "91 94983 55027" -> "+919498355027" (dialled as 919498355027, a
    12-digit local number that doesn't exist: the call to Rehaan ended after 22 s), "094983…" -> "94983…"."""
    d = re.sub(r"[^\d+]", "", num)
    digits = d.lstrip("+")
    if len(digits) == 12 and digits.startswith("91"):
        return "+" + digits
    if len(digits) == 11 and digits.startswith("0"):
        return digits[1:]
    return d


def handle(app, n: str) -> str | None:
    n = FILLER.sub("", n).strip()
    m = CALL.match(n)
    if not m or re.match(r"(?:call|phone|ring) (?:it|that|this|the (?:print|order|slice))\b", n[m.start("verb"):]):
        return None
    who, what = m["who"].strip(), (m["what"] or "").strip()
    what = re.sub(r"^(asked|told|said)\b", lambda x: {"asked": "ask", "told": "tell", "said": "say"}[x.group(1)], what)
    # a time ("at 5 pm", "tomorrow at nine"): said before the verb or after the name, never in what's to be said
    # (a message about "tomorrow" is not a call tomorrow)
    when = None
    clock = f"{m['lead']} {m['mid'] or ''}".strip()
    if clock:
        from batsy import instant

        found = instant._when(clock)
        when = found[0] if found else None
    # "call Karan again", "call him back", "call them again": the person, or the last one called
    again = bool(re.search(r"\s+(?:again|once more|one more time)$", who))
    who = re.sub(r"\s+(?:again|back|once more|one more time)$", "", who).strip()
    prev = _last_called()
    if again and not what and prev and prev.get("purpose"):  # "call Karan again": the same message as last time
        what = prev["purpose"]
    last = getattr(app, "last_call", None) or prev
    if who in ("him", "her", "them", "back", "again", "that number", "the same number") and last:
        return _place(app, last["name"], last["num"], what, when)
    if who == "me":
        name, num = "Jonathan", ME
    elif re.fullmatch(r"[\d +-]{7,}", who):
        name, num = "", re.sub(r"[^\d+]", "", who)
    else:
        found = (m["num"] and (who.title(), re.sub(r"[^\d+]", "", m["num"]))) or _known(who) or contact(who)
        if m["verb"] in ("claude", "cool", "cold") and not found:  # "ask Claude ..." is the AI, not a call
            return None
        if not found:
            return None if len(who.split()) > 3 else f"I can't find {who} in the phone's contacts."
        name, num = found
    return _place(app, name, num, what, when)


def _last_called() -> dict | None:
    """The last call's person, from the saved calls (survives a restart)."""
    try:
        f = max((DATA_DIR / "calls").glob("*.json"), key=lambda x: x.stat().st_mtime)
        d = json.loads(f.read_text())
        return {"name": d.get("name") or "", "num": d["number"], "purpose": d.get("purpose") or ""}
    except (ValueError, OSError, KeyError):
        return None


def _say_time(when) -> str:
    t = when.strftime("%-I:%M %p").replace(":00", "")
    days = (when.date() - dt.date.today()).days
    return f"{t} today" if days == 0 else f"{t} tomorrow" if days == 1 else f"{t} on {when.strftime('%A')}"


def _auto_yes() -> bool:
    """"Auto yes for now": DATA_DIR/auto_yes_calls holds the time until which calls need no yes/no (an hour at most, then
    the question comes back by itself). Only calls; every other confirmation is unchanged."""
    f = DATA_DIR / "auto_yes_calls"
    try:
        until = float(f.read_text().strip())
    except (OSError, ValueError):
        return False
    if time.time() > until:
        f.unlink(missing_ok=True)
        return False
    log.info("call: auto-yes is on for another %d min", (until - time.time()) / 60)
    return True


def _place(app, name: str, num: str, what: str, when=None) -> str:
    num = _dialable(num)
    if _busy.locked() and not when:
        return "I'm already on a call."
    spoken = " ".join(num[-10:])
    later = f" at {_say_time(when)}" if when else ""
    # A call is never placed without asking: said aloud AND shown as a yes / no card on the phone and website, however it
    # was asked (spoken: it asked nothing, waiting 90 s on the very thread running it; typed: it dialled at once). Only a
    # call to himself needs no yes. _confirm_now knows which thread it's on (the voice loop answers itself).
    if num[-10:] != ME and not _auto_yes() and not app._confirm_now(f"Call {name or 'the number'} on {spoken}{later}"
                                                + (f", to {what}" if what else "") + "?"):
        return "Okay, I won't call."
    if when:  # a call for later: kept, and made when its time comes (even after a restart)
        _save_scheduled(_scheduled() + [{"t": when.timestamp(), "num": num, "name": name, "purpose": what}])
        log.info("call: scheduled for %s: %s %s (%s)", when, name or num, what, "typed" if getattr(app, "_typed_turn", False) else "voice")
        return f"Okay, I'll call {name or spoken}{later}" + (f" and {what}." if what else ".")
    app.last_call = {"name": name, "num": num}
    threading.Thread(target=call, args=(app, num, name, what), daemon=True, name="phonecall").start()
    return f"Calling {name or spoken}."


def _brief(name: str, purpose: str) -> str:
    who = "Jonathan himself (your owner)" if name == "Jonathan" else (name or "someone you don't know yet")
    unknown = "" if name else (
        "You DON'T KNOW who you're talking to. Your first words: say who you are (Batsy, Jonathan's assistant) and ask who "
        "you're speaking with, nothing else yet (\"Hi, this is Batsy, Jonathan's assistant. Who am I speaking with?\"); "
        "keep the reason for the call until they've said their name. Use their name from then on, and the moment you "
        "learn it put [NAME: their name] at the end of that reply (it isn't spoken). If they won't say, carry on without it. ")
    return (unknown + "You are Batsy, Jonathan's assistant, speaking on a real phone call (Jonathan is a student in India who "
            f"runs a small 3D printing business). You are talking to {who}. Why Jonathan wants this call: "
            f"{purpose or 'just to say hi and check in'}.\n"
            "The call is Jonathan's: whatever you ask or tell them is his, so say it as his (\"Jonathan is asking if you're "
            "coming to ...\", \"Jonathan wants you to ...\", \"Jonathan asked me to tell you ...\"), never as your own "
            "question. In your very first words say who you are and the point of the call, in one go (\"Hi Rehaan, it's "
            "Batsy, Jonathan's assistant. Jonathan is asking if ...\"). But when you're talking to Jonathan himself, talk "
            "to him directly, in your own voice (\"Hi Jonathan, it's Batsy. How was your day?\"). "
            "Talk like a friendly person on the phone: one or two short sentences each turn, plain spoken words "
            "(no lists, no emoji, no markdown). Say you're Batsy, Jonathan's assistant, when you introduce "
            "yourself (not to Jonathan). Do what the call is for, answer what they ask if you can, don't make up "
            "facts. Never agree to anything on Jonathan's behalf: a time, a place, a delivery, a price, a favour, his "
            "availability. When they ask for or propose something only Jonathan can decide, say you'll check with him "
            "right now (one short holding sentence), then end your reply with [ASK: one yes/no question for Jonathan, "
            "with the details, e.g. Rehaan wants the print delivered at college around 1 pm today. Can you do that?]. "
            "You'll then be told what Jonathan said: pass it on exactly. If Jonathan doesn't answer, tell them Jonathan "
            "will confirm with them himself. Their words come "
            "from speech recognition over a phone line: if something makes no sense, ask them to repeat it. When "
            "the purpose is done and they've said bye (or want to end), say a short goodbye and end your reply "
            "with [END].")


FOLLOWUPS = DATA_DIR / "call_followups.json"


def _followups() -> list[dict]:
    try:
        return json.loads(FOLLOWUPS.read_text())
    except (OSError, ValueError):
        return []


def _save_followups(items: list[dict]) -> None:
    FOLLOWUPS.write_text(json.dumps(items, indent=1))


def _home(app, look: float = 2.0) -> bool:
    """Is it him in front of the camera right now: his face recognised (0.45+) in a frame from the last `look`
    seconds. The watcher's "here" wasn't enough: once he's been seen it stays true for any face in view, so with
    someone else at home Batsy asked the room and took background talk ("and yeah") as his yes. No camera: not home
    (the caller is told he'll be asked later, never a guess)."""
    import cv2

    from batsy import faces, presence

    pr = getattr(app, "presence", None)
    if pr is None or not getattr(pr, "is_alive", lambda: False)() or presence.private():
        return False
    end, last = time.time() + look, 0.0
    while time.time() < end:
        try:
            m = presence.frame_path().stat().st_mtime
            if m != last and time.time() - m < 3:
                last = m
                img = cv2.imread(str(presence.frame_path()))
                if img is not None and any(n and sc >= 0.45 for n, sc, _ in faces.who(img)):
                    return True
        except OSError:
            pass
        time.sleep(0.25)
    return False


def back_home(app) -> None:
    """He's back: each question a caller left while he was out is asked now, and they're called back with the
    answer. An unanswered one waits for next time."""
    if _busy.locked():
        return
    items = _followups()
    for f in list(items):
        if time.time() - f["t"] > 3 * 86400:  # three days on: too old to call about
            items.remove(f)
            continue
        ago = round((time.time() - f["t"]) / 60)
        when = f"{ago} minutes ago" if ago < 90 else f"{round(ago / 60)} hours ago"
        who = f['name'] or 'a caller'
        if _is_open(f["question"]):  # "what time are you going?" is not a yes / no: he types or says the answer
            said = _ask_free(app, f"While you were out, {who} asked on the phone ({when}): {f['question']} "
                                  f"Type or say what I should tell them, and I'll call them back.", wait=300)
            if not said:
                break
            answer = f"he says: \"{said}\""
        else:
            yes = _ask_jonathan(app, f"While you were out, {who} asked on the phone ({when}): "
                                     f"{f['question']} Yes or no? I'll call them back with your answer.", wait=90)
            if yes is None:  # no answer: not a no, asked again next time he's back
                break
            answer = "YES, it's confirmed" if yes else "NO, he can't do that"
        items.remove(f)
        _save_followups(items)
        purpose = (f"you're calling {f['name'] or 'them'} back about what they asked earlier: \"{f['question']}\". "
                   f"Jonathan's answer: {answer}. Tell them; if it's no, ask what else would work for them.")
        call(app, f["num"], f["name"], purpose)
    _save_followups(items)


_NOT_NAMES = {"hello", "hi", "hey", "yes", "yeah", "yep", "who", "whos", "who's", "speaking", "this", "is", "what", "sorry",
              "okay", "ok", "hmm", "um", "uh", "batsy", "jonathan", "wrong", "number", "me", "you", "i", "the", "a", "no",
              "pardon", "again", "repeat", "can", "could", "tell", "calling", "from", "here"}


def _their_name(text: str) -> str:
    """The name in their first answer to "who am I speaking with": "this is Anil", "Anil here", "Anil Kumar". "" if
    it isn't one (a question back, a "hello")."""
    t = re.sub(r"[^\w ',-]", " ", text or "").strip()
    m = re.search(r"\b(?:this is|it'?s|it is|i am|i'm|my name is|name'?s|here is|call me)\s+([a-z]+(?: [a-z]+)?)", t, re.I)
    words = [re.sub(r"[^\w']", "", w) for w in (m.group(1) if m else t).split()]
    words = [w for w in words if w and w.lower() not in _NOT_NAMES][:2]
    if not words or (not m and len(t.split()) > 3):
        return ""
    return " ".join(w.capitalize() for w in words)


def _is_open(question: str) -> bool:
    """A question that isn't answered by yes or no: "what time are you going?", "which day works?"."""
    q = question.strip().lower()
    return bool(re.search(r"\b(what|when|which|where|who|how|why)\b", q)) and not re.match(r"(do|does|can|could|are|is|will|would|should|have|did)\b", q.split("?")[-2] if q.count("?") > 1 else q)


def _ask_free(app, question: str, wait: float = 300) -> str:
    """Like _ask_jonathan, but the answer is his own words (typed in the app or chat). "" if none comes."""
    req = {"question": question, "done": threading.Event(), "answer": "", "free": True, "t": time.time()}
    app.phone_event(question, question=True)
    app.confirm_request = req
    try:
        req["done"].wait(timeout=wait)
    finally:
        if app.confirm_request is req:
            app.confirm_request = None
    return str(req["answer"] or "").strip()


def _ask_jonathan(app, question: str, wait: float = 45) -> bool | None:
    """Mid-call, a yes / no for Jonathan: asked out loud on the laptop and on the phone app (a typed yes / no answers
    it). None when he doesn't answer within `wait` seconds (the caller is holding)."""
    req = {"question": question, "done": threading.Event(), "answer": False, "strict": True}  # (his voice, a short
    app.phone_event(question, question=True)                                                 # clear yes / no only)
    app.confirm_request = req
    try:
        got = req["done"].wait(timeout=wait)
    finally:
        if app.confirm_request is req:
            app.confirm_request = None
    return bool(req["answer"]) if got else None


def _voice(text: str, voice) -> tuple[bytes, int]:
    """Jenny's voice as raw 16-bit mono samples, and their rate."""
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        if hasattr(voice, "synthesize_wav"):
            voice.synthesize_wav(text, wf)
        else:
            voice.synthesize(text, wf)
    buf.seek(0)
    with wave.open(buf) as wf:
        rate, pcm = wf.getframerate(), wf.readframes(wf.getnframes())
    return pcm + b"\0" * (rate // 5 * 2), rate  # (a short tail: the end isn't clipped)


def _say(sink: str, text: str, voice) -> float:
    """Jenny's voice, into the call. Returns how long it played."""
    pcm, rate = _voice(text, voice)
    # -a: raw samples on stdin (without it pw-play took them for a file, failed, and nothing was said into the call)
    cp = subprocess.run([*SSH, HOST, f"pw-play -a --target {sink} --rate {rate} --channels 1 --format s16 -"],
                        input=pcm, capture_output=True, timeout=60)
    if cp.returncode:
        log.warning("call: couldn't play into the call: %s", cp.stderr.decode(errors="replace").strip()[-200:])
    return len(pcm) / 2 / rate


class _Ear:
    """The other person's side of the call, from the HP: whole utterances (energy against the line's own noise).
    A reader thread drains the stream all the time; what arrives while Batsy talks is dropped (no hearing itself)."""

    def __init__(self, src: str):
        self.p = subprocess.Popen([*SSH, HOST, f"pw-record -a --target {src} --rate {RATE} --channels 1 --format s16 -"],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.q: queue.Queue = queue.Queue()
        self.speaking = False
        self.mute_until = 0.0
        self.closed = False
        threading.Thread(target=self._read, daemon=True, name="call-ear").start()

    def _read(self):
        while True:
            data = self.p.stdout.read(FRAME)
            if not data or len(data) < FRAME:
                self.q.put(None)
                return
            if not self.speaking and time.time() >= self.mute_until:
                self.q.put(data)

    def drain(self):
        while not self.q.empty():
            if self.q.get_nowait() is None:
                self.closed = True

    def utterance(self, wait: float) -> np.ndarray | None:
        """Their next sentence (None: silence for `wait` seconds, or the call's audio ended)."""
        floor, voiced, quiet, got, t0 = 300.0, 0, 0, [], time.time()
        while True:
            try:
                data = self.q.get(timeout=0.5)
            except queue.Empty:
                data = b""
            if data is None:
                self.closed = True
                return np.frombuffer(b"".join(got), dtype=np.int16) if voiced >= 10 else None
            if data:
                rms = float(np.sqrt(np.mean(np.frombuffer(data, dtype=np.int16).astype(np.float32) ** 2)))
                if not got:
                    floor = 0.97 * floor + 0.03 * rms if rms < floor * 2 else floor
                loud = rms > max(350, floor * 2.5)
                if loud or got:
                    got.append(data)
                    voiced += loud
                    quiet = 0 if loud else quiet + 1
                    if voiced < 3 and quiet > 10:  # a click, not speech
                        got, voiced, quiet = [], 0, 0
                    elif voiced >= 3 and (quiet > 40 or len(got) > 50 * 15):  # 0.8 s quiet, or 15 s
                        return np.frombuffer(b"".join(got), dtype=np.int16)
                    continue
            if not got and time.time() - t0 > wait:
                return None

    def close(self):
        try:
            self.p.kill()
        except OSError:
            pass


def call(app, num: str, name: str, purpose: str, incoming: bool = False) -> None:
    from piper import PiperVoice

    from batsy import groq
    from batsy.config import MODELS_DIR

    with _busy:
        app.overlay.send("status", text=("Answering " if incoming else "Calling ") + (name or num)) \
            if getattr(app, "overlay", None) else None
        # everything for the first words made before dialling: the HP plays them the instant they answer (it took
        # 3-4 s after "hello": slow answer checks, then the voice loading, the model, the voice, a new connection)
        voice = PiperVoice.load(str(MODELS_DIR / "piper" / f"{app.cfg.get('voice.piper_voice')}.onnx"))
        msgs = [{"role": "system", "content": _brief(name, purpose)},
                {"role": "user", "content": "(The phone rang and you're answering it now. Your first words as you pick "
                                            "up.)" if incoming else "(The call is about to connect. Your opening words, "
                                            "as they pick up.)"}]
        opener, _ = groq.chat(msgs, max_tokens=120)
        opener = re.sub(r"<think>.*?</think>", "", opener or "", flags=re.S).replace("[END]", "").strip() \
            or (f"Hi {name}, it's Batsy." if name else "Hi, this is Batsy, Jonathan's assistant.")
        pcm, rate = _voice(opener, voice)
        subprocess.run([*SSH, HOST, "cat > ~/batsy-phone/opener.raw"], input=pcm, capture_output=True, timeout=30)
        script = "answer.sh" if incoming else f"dial.sh {num}"
        r = _ssh(f"~/batsy-phone/{script} ~/batsy-phone/opener.raw {rate}", timeout=90).stdout.strip().split()
        if incoming and (not r or r[0] != "ANSWERED"):
            _tell(app, f"{name or 'The caller'} hung up before I could answer.")
            return
        if not r or r[0] != "ANSWERED":
            _tell(app, {"NOANSWER": f"{name or 'They'} didn't pick up.", "ENDED": f"The call to {name or num} didn't go through.",
                          "NOPHONE": "The phone isn't connected to the HP."}.get(r[0] if r else "", "I couldn't place the call."))
            return
        _, d0, sink, src = r
        stt = app.stt
        if stt is None:
            from batsy.voice.stt import Transcriber

            stt = Transcriber(app.cfg)
        ear = _Ear(src)

        def watch():  # they hung up (or the line dropped): the conversation stops at once
            while not ear.closed:
                time.sleep(3)
                try:
                    n = _ssh("adb shell dumpsys telecom | grep -c ' - SET_DISCONNECTED'", timeout=15).stdout.strip()
                    if n.isdigit() and int(n) > int(d0):
                        log.info("call: they hung up")
                        ear.closed = True
                        ear.q.put(None)
                        return
                except Exception:
                    pass

        threading.Thread(target=watch, daemon=True, name="call-watch").start()
        msgs.append({"role": "assistant", "content": opener})
        said, t0, silent = [("Batsy", opener)], time.time(), 0
        log.info("call: Batsy: %s", opener)
        ear.mute_until = time.time() + len(pcm) / 2 / rate + 0.3  # (the HP is saying the opener now)
        first = True
        try:
            while time.time() - t0 < MAX_CALL and not ear.closed:
                if first:  # the opener is already playing on the HP: straight to listening
                    first = False
                else:
                    if ear.closed:  # they hung up while it was listening: nothing more to say into a dead line
                        break
                    reply, _ = groq.chat(msgs, max_tokens=160)
                    reply = re.sub(r"<think>.*?</think>", "", reply or "", flags=re.S).strip() or "Sorry, could you say that again?"
                    # a goodbye ends the call even without [END] ("Talk to you later." and Rehaan had to ask it to
                    # cut the call); and so does them asking to hang up
                    bye = re.search(r"\b(?:bye|goodbye|talk (?:to you )?(?:later|soon)|take care|have a (?:good|great|nice) "
                                    r"(?:day|one|evening))\b[.!]*$", reply.replace("[END]", "").strip(), re.I)
                    asked = said and said[-1][0] != "Batsy" and re.search(
                        r"\b(?:cut|end|hang up|disconnect|drop|close) (?:the |this )?(?:call|phone|line)\b|\bbye\b", said[-1][1], re.I)
                    nm = re.search(r"\[NAME:\s*(.+?)\]", reply)
                    if nm:  # they said who they are: used from now on, and remembered (the saved call carries it)
                        name = re.sub(r"[^\w .'-]", "", nm.group(1)).strip().title() or name
                        reply = reply.replace(nm.group(0), "").strip()
                        log.info("call: they are %s", name)
                    done = "[END]" in reply or bool(bye) or bool(asked)
                    reply = reply.replace("[END]", "").strip()
                    ask = re.search(r"\[ASK:\s*(.+?)(?:\]|$)", reply, re.S)  # (the closing bracket isn't always there)
                    if ask:  # something only Jonathan can decide: he's asked now, the caller holds
                        reply = reply[:ask.start()].strip() or "Give me a moment, let me check with Jonathan."
                        done = False
                    reply = re.sub(r"\[(?:ASK|NAME|END)\b[^\]]*\]?", "", reply).strip() or reply  # no tag is ever spoken
                    msgs.append({"role": "assistant", "content": reply + (" [END]" if done else "")})
                    said.append(("Batsy", reply))
                    log.info("call: Batsy: %s", reply)
                    if ear.closed:  # (hung up while it was thinking)
                        said.pop()
                        break
                    ear.speaking = True
                    try:
                        _say(sink, reply, voice)
                    finally:
                        ear.speaking, ear.mute_until = False, time.time() + 0.3  # (a little echo tail)
                    ear.drain()
                    if done:
                        break
                    if ask:
                        q = ask.group(1).strip()
                        log.info("call: asking Jonathan: %s", q)
                        said.append(("Batsy → Jonathan", q))
                        yes = _ask_jonathan(app, f"{name or 'They'} on the phone: {q}") if _home(app) else None
                        if ear.closed:
                            break
                        if yes is None:  # not home, or no answer: asked when he's back, and they're called back
                            _save_followups(_followups() + [{"num": num, "name": name, "question": q, "t": time.time()}])
                            log.info("call: Jonathan %s; asking him later", "isn't home" if not _home(app) else "didn't answer")
                        said.append(("Jonathan", {True: "yes", False: "no", None: "(no answer)"}[yes]))
                        log.info("call: Jonathan said %s", {True: "yes", False: "no", None: "nothing"}[yes])
                        msgs.append({"role": "user", "content": {
                            True: "(Jonathan said YES to that. Tell them it's confirmed.)",
                            False: "(Jonathan said NO, he can't do that. Tell them kindly, and ask what else would work "
                                   "for them, or say he'll call them to sort it out.)",
                            None: "(Jonathan isn't available right now. Tell them you'll ask him as soon as he's back and "
                                  "call them back with his answer. Don't say yes or no for him.)"}[yes]})
                        ear.drain()
                        continue
                audio = ear.utterance(wait=12)
                if ear.closed and audio is None:
                    break
                if audio is None:
                    silent += 1
                    if silent >= 2:
                        msgs.append({"role": "user", "content": "(No answer for a while. Say goodbye and end.)"})
                    else:
                        msgs.append({"role": "user", "content": "(They said nothing. Check they're still there.)"})
                    continue
                silent = 0
                if ear.closed and len(audio) < RATE * 2:  # the line after they hung up, not words
                    break
                heard = stt.transcribe(audio, quiet=True).strip()
                log.info("call: %s: %s", name or "them", heard)
                note = ""
                if not name and len(said) <= 3 and (guess := _their_name(heard)):  # who they are: kept, so it's known next time
                    name, note = guess, f" (their name is {guess})"
                    log.info("call: they are %s", name)
                said.append((name or "Them", heard or "(unclear)"))
                msgs.append({"role": "user", "content": (heard or "(unclear audio)") + note})
                if ear.closed:
                    break
        except Exception:
            log.exception("call")
        finally:
            ear.close()
            _ssh("adb shell input keyevent KEYCODE_ENDCALL", timeout=20)
        _after(app, num, name, purpose, said, time.time() - t0)


def commitments(app, who: str, purpose: str, said: list) -> list[str]:
    """What JONATHAN now has to do because of this call (not what Batsy or the caller does), with the time if one was
    said: each goes on his to-do list, and a timed one gets a reminder 30 minutes ahead. ("Rehaan wants the print at
    college around 1 pm": a Jarvis puts that on the list by itself.) Returns the to-dos added, said back to him."""
    import datetime as dt

    from batsy import groq
    from batsy.memory_store import get_store
    from batsy.tools import monitor

    if who == "Jonathan" or not any(w not in ("Batsy", "Batsy → Jonathan") for w, _ in said):
        return []
    now = dt.datetime.now()
    talk = "\n".join(f"{w}: {t}" for w, t in said)
    try:
        out, _ = groq.chat([
            {"role": "system", "content": f"Now is {now:%A %d %B %Y %H:%M}. From this phone call between Batsy (Jonathan's "
             "assistant) and a caller, list what JONATHAN himself must still do because of it: things he agreed to, or the "
             "caller asked of him, with the time if one was said. Not what Batsy already did, not what the caller will do. "
             'Reply with JSON only: {"todos": [{"text": "short imperative, with the person", "when": "YYYY-MM-DD HH:MM or empty"}]}. '
             "Nothing is a valid answer. Only what the transcript supports."},
            {"role": "user", "content": f"Caller: {who}\nWhy Batsy called: {purpose or 'incoming call'}\n{talk}"}], max_tokens=250)
        import json as _json

        data = _json.loads(re.search(r"\{.*\}", re.sub(r"<think>.*?</think>", "", out or "", flags=re.S), re.S).group(0))
    except Exception as e:
        log.warning("call commitments: %s", e)
        return []
    st, added = get_store(), []
    for t in (data.get("todos") or [])[:4]:
        text, when = str(t.get("text") or "").strip(), str(t.get("when") or "").strip()
        if len(text) < 6:
            continue
        try:
            at = dt.datetime.strptime(when, "%Y-%m-%d %H:%M") if when else None
        except ValueError:
            at = None
        day = (at or now).date().isoformat()
        if any(text.lower()[:25] in r["text"].lower() for r in st.agenda_for(day)):
            continue  # already on the list
        st.add_agenda(day, text + (f" ({at:%-I:%M %p})" if at else ""))
        if at and at > now + dt.timedelta(minutes=35):
            monitor.add_reminder((at - dt.timedelta(minutes=30)).timestamp(), text)
        added.append(text + (f" at {at:%-I:%M %p}" if at else ""))
        log.info("call: to-do for Jonathan: %s %s", text, when)
    return added


def _tell(app, text: str) -> None:
    """Said on the laptop and sent to the phone app (announce does both): a call asked from the phone has its
    answer there too."""
    app.announce(text, kind="call")


def _after(app, num: str, name: str, purpose: str, said: list, secs: float) -> None:
    """Every call ends with what happened: who said what, the answer to what the call was for, anything for Jonathan
    to do. Said on the laptop, sent to the phone app, and kept with the transcript (DATA_DIR/calls/)."""
    from batsy import groq

    who = name or " ".join(num[-10:])
    theirs = [t for w, t in said if w != "Batsy" and t and t != "(unclear)"]
    mins = f"{round(secs)} seconds" if secs < 90 else f"{round(secs / 60)} minutes"
    talk = "\n".join(f"{w}: {t}" for w, t in said)
    summary = ""
    if not theirs:
        summary = f"The call with {who} lasted {mins}, but they didn't say anything I could make out."
    else:
        try:
            summary, _ = groq.chat([
                {"role": "system", "content": "You are Batsy. You just finished a phone call you made for Jonathan, and "
                 "now you're telling Jonathan how it went: speak TO Jonathan, and call the other person by name "
                 "(\"Rehaan said he wants…\", never \"you asked\" for what they said). Two or three short spoken "
                 "sentences: whether the call did what it was for (the answer to what was asked), anything they asked "
                 "for or promised, and anything Jonathan needs to do. Skip lines that are clearly speech-recognition "
                 "noise. Only what is in the transcript; no greeting."},
                {"role": "user", "content": f"Called: {who}\nWhat the call was for: {purpose or 'saying hi'}\n"
                 f"Length: {mins}\nTranscript (speech recognition, may have errors):\n{talk}"}], max_tokens=160)
            summary = re.sub(r"<think>.*?</think>", "", summary or "", flags=re.S).strip()
        except Exception as e:
            log.warning("call summary: %s", e)
        summary = summary or f"The call with {who} lasted {mins}. " + f"They said: {theirs[-1]}"
    d = DATA_DIR / "calls"
    d.mkdir(exist_ok=True)
    (d / f"{time.strftime('%Y-%m-%d %H%M')} {name or num}.json").write_text(json.dumps(
        {"number": num, "name": name, "purpose": purpose, "seconds": round(secs), "summary": summary, "said": said},
        indent=1))
    log.info("call summary: %s", summary)
    try:  # and on screen: the summary big, the conversation under it
        if getattr(app, "cockpit", None):
            app.cockpit.show_call(f"Call with {who} · {mins}", summary, said)
        elif getattr(app, "overlay", None):
            app.overlay.say(f"Call with {who}: {summary}")
    except Exception as e:
        log.warning("call summary on screen: %s", e)
    todo = []
    try:
        todo = commitments(app, name, purpose, said)
    except Exception:
        log.exception("call commitments")
    _tell(app, (f"{who} called. " if purpose.startswith("(incoming)") else f"Call with {who} done. ") + summary
          + (f" I've added to your list: {'; '.join(todo)}." if todo else ""))


# --- incoming calls -------------------------------------------------------------------------------------------------
_ring: dict = {"num": None, "decline": False, "gone": False}
DECLINE = re.compile(r"^(?:please |batsy )*(?:don'?t (?:answer|pick up|take)(?: it| the call| that)?|decline(?: it| the call)?|"
                     r"reject(?: it| the call)?|ignore (?:it|the call|that)|cut (?:it|the call))$")
_names: dict = {"t": 0.0, "by_num": {}}


def contact_names() -> list[str]:
    """Every name saved in the phone (cached a day; the phone is on the HP, so it's read there)."""
    f = DATA_DIR / "contact_names.json"
    try:
        if time.time() - f.stat().st_mtime < 86400:
            return json.loads(f.read_text())
    except (OSError, ValueError):
        pass
    try:
        cp = _ssh("adb shell content query --uri content://com.android.contacts/data/phones --projection display_name",
                  timeout=30)
        names = sorted({m.group(1).strip() for m in re.finditer(r"display_name=(.*)$", cp.stdout, re.M)
                        if re.search(r"[A-Za-z]{3}", m.group(1)) and not re.search(r"\d{3}|[*#]", m.group(1))})
        if names:
            f.write_text(json.dumps(names))
        return names
    except Exception:
        return []


def name_for(num: str) -> str:
    """'+916382592395' -> 'karan loyola jr' from the phone's contacts (cached 10 minutes)."""
    if time.time() - _names["t"] > 600:
        cp = _ssh("adb shell content query --uri content://com.android.contacts/data/phones "
                  "--projection display_name:data1", timeout=30)
        by = {}
        for ln in cp.stdout.splitlines():
            m = re.search(r"display_name=(.*?), data1=(.*)$", ln)
            if m:
                by.setdefault(re.sub(r"\D", "", m.group(2))[-10:], m.group(1).strip())
        _names.update(t=time.time(), by_num=by)
    return _names["by_num"].get(re.sub(r"\D", "", num or "")[-10:], "")


def decline(app, n: str) -> str | None:
    """'don't answer' while it rings."""
    if _ring["num"] is None or not DECLINE.match(n):
        return None
    _ring["decline"] = True
    return "Okay, I won't answer it."


def _on_ring(app, num: str) -> None:
    if _busy.locked():
        return
    name = name_for(num)
    who = name or (" ".join(num[-10:]) if num else "an unknown number")
    _ring.update(num=num or "?", decline=False, gone=False)
    ck = getattr(app, "cockpit", None)
    asleep = ck is not None and getattr(ck, "night", False) and time.time() < getattr(ck, "asleep_until", 0)
    try:
        if asleep:  # (asleep: no voice; Batsy answers and takes a message, it's there in the morning)
            app.phone_event(f"{who} is calling. I'm answering and taking a message.")
        else:
            app.announce(f"{who} is calling. I'll answer and take a message, unless you say don't answer.")
        for _ in range(16):  # ~8 s to say "don't answer"
            time.sleep(0.5)
            if _ring["gone"]:  # they gave up before Batsy answered
                _tell(app, f"Missed call from {who}.")
                return
            if _ring["decline"]:
                _ssh("adb shell input keyevent KEYCODE_ENDCALL", timeout=15)
                log.info("call: declined %s", who)
                return
        if re.sub(r"\D", "", num or "")[-10:] == ME:  # it's him, from his own phone: no message to take for himself
            call(app, num, "Jonathan", "(incoming) Jonathan is calling from his own phone. You're talking to Jonathan "
                 "himself: greet him by name and help with what he says; any decision is his own, so never use [ASK].",
                 incoming=True)
            return
        home = _home(app)
        purpose = (f"(incoming) {who} is calling Jonathan. Jonathan " + ("is home but not on the phone" if home else "is out")
                   + ". Take a message: who they are (if not known) and what they want; answer simple questions; "
                   "anything only Jonathan can decide goes through [ASK]. Don't promise a callback time.")
        call(app, num or "unknown", name, purpose, incoming=True)
    finally:
        _ring.update(num=None, decline=False, gone=False)


SCHEDULED = DATA_DIR / "calls_scheduled.json"


def _scheduled() -> list[dict]:
    try:
        return json.loads(SCHEDULED.read_text())
    except (OSError, ValueError):
        return []


def _save_scheduled(items: list[dict]) -> None:
    SCHEDULED.write_text(json.dumps(items, indent=1))


def cancel_scheduled(who: str = "") -> list[dict]:
    """Scheduled calls to `who` (a name or number; empty = all) are dropped. Returns the ones cancelled."""
    items, gone = _scheduled(), []
    w = (who or "").lower().strip()
    keep = []
    for c in items:
        if not w or w in (c.get("name") or "").lower() or w.split(" ")[0] in (c.get("name") or "").lower() \
                or re.sub(r"\D", "", w)[-10:] and re.sub(r"\D", "", w)[-10:] == re.sub(r"\D", "", c["num"])[-10:]:
            gone.append(c)
        else:
            keep.append(c)
    if gone:
        _save_scheduled(keep)
        log.info("call: cancelled %s", ", ".join(c["name"] or c["num"] for c in gone))
    return gone


def _run_scheduled(app) -> None:
    """Calls whose time has come: made now. Over 20 minutes late (Batsy was off): not made, and said."""
    items = _scheduled()
    due = [c for c in items if c["t"] <= time.time()]
    if not due or _busy.locked():
        return
    c = due[0]
    _save_scheduled([x for x in items if x is not c and x != c])
    if time.time() - c["t"] > 1200:
        _tell(app, f"I missed the call to {c['name'] or c['num']} I had for {_say_time(dt.datetime.fromtimestamp(c['t']))}. "
                   "Say call them if you still want it.")
        return
    log.info("call: the scheduled call to %s", c["name"] or c["num"])
    app.last_call = {"name": c["name"], "num": c["num"]}
    threading.Thread(target=call, args=(app, c["num"], c["name"], c["purpose"]), daemon=True, name="phonecall").start()


def start_watch(app) -> None:
    """Watch the phone on the HP for incoming calls (restarted if the link drops)."""
    def loop():
        while True:
            try:
                p = subprocess.Popen([*SSH, HOST, "~/batsy-phone/ring_watch.sh"], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True)
                for ln in p.stdout:
                    ln = ln.strip()
                    if ln.startswith("RING") and not _busy.locked():
                        num = ln[4:].strip()
                        log.info("call: ringing (%s)", num or "unknown")
                        threading.Thread(target=_on_ring, args=(app, num), daemon=True, name="ring").start()
                    elif ln == "IDLE" and _ring["num"] and not _busy.locked():
                        _ring["gone"] = True  # (stopped ringing before it was answered: a missed call)
                p.wait()
            except Exception as e:
                log.warning("ring watch: %s", e)
            time.sleep(15)

    threading.Thread(target=loop, daemon=True, name="ring-watch").start()

    def schedule():
        while True:
            time.sleep(15)
            try:
                _run_scheduled(app)
            except Exception:
                log.exception("scheduled calls")

    threading.Thread(target=schedule, daemon=True, name="call-schedule").start()
