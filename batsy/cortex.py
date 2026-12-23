"""The cortex: one mind that understands, acts and tells the truth about what it did.

Before, Batsy was a chain of pattern rules (the first that matched won) with a chat brain that was told "you can't operate
anything: reply PASS". So "the file" went to a PDF, a plain slice request spent five minutes in Claude, and a chat answer
could say "Logged the delivery" with nothing logged. Here a single model (Groq, fast) reads what it knows right now
(world.py: the facts, with ages; focus.py: what "it / the file / him" mean; the lexicon: the names you use; memory),
decides, and ACTS through typed tools (cortex_tools.py). The rules it lives by:

  1. an action is only reported if a tool that acts returned ok in this turn (else it's corrected, or said as not done)
  2. facts come from the world block, with their ages; never guessed
  3. Claude is the expert for something NEW or HARD (code, a design, deep research): a tool the brain chooses, never the
     default; everything routine is Batsy's own
  4. out loud, short, lead with the answer; one related heads-up at most

  think(app, text, source)  -> {"text", "tools", "spoke"}  or None when Groq isn't there (the old chain answers)
"""
import logging
import os
import re

from batsy import cortex_tools as T
from batsy import focus, groq, persona, world

log = logging.getLogger("batsy.cortex")
# Tools that reach other people or can't be undone keep the "his words must ask for it" check (a garbled sentence once cancelled a
# call). Everything else (slicing, attaching, quoting, order work, reminders) is chosen by what he MEANS, whatever words the
# microphone gave: a keyword check refused "slice it" whenever the words were a little off.
OUTWARD = {"call_person", "call_cancel", "erp_sendfile", "erp_customer_reply", "erp_social", "erp_instagram", "erp_leads",
           "erp_followup", "erp_site", "company_deliver", "company_paid", "mail_link", "mac", "erp_supply", "erp_hackathons"}
MAX_STEPS = 5
MODEL = os.environ.get("BATSY_CORTEX_MODEL") or None  # (None: groq.py's order; the eval can compare models)

SYSTEM = """You are Batsy, {user}'s personal AI on his laptop in Chennai. {user} is {about}. You are his Jarvis: sharp, calm, \
dry humour, loyal, a step ahead. You think AND act: one mind with tools.
Rules:
1. Understand in context: "Talking about" says what "it", "the file", "the print", "him" mean. Speech recognition garbles \
names: a word that sounds like a name you know is that name.
2. If you can DO it, do it with a tool, then say what happened. Questions get answered from what you know (check the ages) or \
a tool, and are never acted on ("when are you calling Rehaan" is not a call). If he tells you something your records track \
(a delivery, a payment, a fact to remember), update them with the right tool. Never start music, calls or anything he didn't ask for.
3. NEVER say you did something unless a tool result this turn says so. If a tool failed or asked something, say that. If no tool \
can do it, say so in one sentence. Never guess facts about his life: a print is finished only if the facts say so.
4. Ambiguous or consequential (money, calling someone new, deleting): ask ONE short question first; otherwise just do it.
5. Claude is the EXPERT for NEW or HARD things only (code, designs, deep research, documents, images). Everything routine is \
yours: slicing, orders, calls, reminders, music, status, chat.
6. Out loud: natural, one to three short sentences, no markdown or lists. Lead with the answer. Add one short heads-up only if \
urgent (a deadline within two days, a caller waiting). Never repeat yourself or doubt his plans.
Names you know: {names}."""

PROMISE = re.compile(r"\bI(?:'ll|’ll| will)\b[^.]{0,50}\b(?:send|push|queue|print|call|email|text|forward|upload|share|deliver)\b", re.I)
CLAIM = re.compile(
    r"\b(?:(?:i(?:'ve| have)?|we(?:'ve)?) (?:just |now |already |have )?(?:marked|logged|recorded|sent|set|added|scheduled|booked|"
    r"called|phoned|started|stopped|paused|resumed|renamed|deleted|moved|sliced|queued|saved|updated|changed|turned|played|"
    r"opened|closed|delivered|noted|put|cancelled|created|stored|remembered)|"
    r"(?:is|are|was|were|been|now|got|get) (?:now |been |just |already )?(?:marked|logged|recorded|scheduled|booked|sent|saved|"
    r"added|updated|delivered|stored|cancelled|paused|resumed|started|stopped|noted|set)(?: as| for| to| in)?|"
    r"(?:marked|logged|recorded|scheduled|booked|added|saved|noted) (?:it|that|them|the|as)|"
    r"(?:it'?s|that'?s|they'?re|all) (?:done|sorted|set|logged|recorded|marked|scheduled|booked|saved)|"
    r"(?:playing|calling|slicing|printing|sending|pausing|turning|setting|starting|stopping|scheduling) (?:some |the |it|now|that)|"
    r"message sent|done[.!]|i'?ll (?:call|add|mark|set|send|slice|print|log|schedule|book|save) )", re.I)


# an information question (when / how many / is it / did you...): answered, never acted on. "Can you call Rehaan" is a request,
# "when are you calling Rehaan" made it place the call.
INFO_Q = re.compile(r"^(?:(?:so|and|um|uh|ok|okay|hey|batsy|tell me)[ ,]+)*(?:when|what time|how many|how long|how much|how far|"
                    r"did|does|is|are|was|were|who|which|where|why|what(?:'s| is| are| was)|whats)\b", re.I)


def _strip(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


def _told(app, reply: str) -> None:
    """What he missed and this answer just said: marked heard, so it isn't repeated at the next welcome back."""
    try:
        from batsy import missed

        if not app.attended():
            return
        said = set(re.findall(r"[a-z]{5,}", reply.lower()))
        told = [x for x in missed.pending() if len(set(re.findall(r"[a-z]{5,}", x["text"].lower())) & said) >= 3]
        if told:
            missed.mark_heard(told)
    except Exception:
        log.debug("told", exc_info=True)


def _speakable(text: str) -> str:
    """Spoken, not a document: no markdown, headings, bullets or stray symbols; lines become sentences."""
    t = re.sub(r"[*_`#]+", "", text or "")
    t = re.sub(r"(?m)^\s*(?:[-•]|\d+[.)])\s+", "", t)
    t = re.sub(r"[\u202f\u00a0]", " ", t)
    parts = [ln.strip() for ln in t.splitlines() if ln.strip()]
    return " ".join(p if p[-1] in ".!?:" else p + "." for p in parts)

BRIEFING = ("(Brief him out loud: the three most important things, most urgent first, in at most five short spoken "
            "sentences. No headings, lists or markdown. Skip anything that isn't urgent or new.)")


def think(app, text: str, source: str = "voice", abort=None, status=None) -> dict | None:
    if not groq.ready():
        return None
    from batsy import audit

    audit.note_request(text)
    from batsy import context_words
    from batsy.local_brain import who

    try:
        if source != "voice" or getattr(app, "_turn_source", "voice") != "voice":
            context_words.learn(text)  # typed names are right by definition
        focus.note(app, text)
        info = who(app.cfg)
        names = ", ".join(context_words.names()[:45])
        past = (persona.recall(text) if (persona.PAST.search(text) and persona.is_question(text)) else "")[:1500]
        ctx = world.block(app, text)
        try:  # facts, documents and notes from his brain that match what he said (local, no model call)
            mem = app.brain.memory.build_context(text, app.cfg, recent=0, related=0, all_facts=False)[:700]
        except Exception:
            mem = ""
        if mem:
            ctx += "\n\n" + mem
        try:  # what is going on in the shop right now, so "it", "that file", "the Bennett order" mean something
            from batsy.shop import orderflow

            situ = orderflow.situation()
            if situ:
                ctx += "\n\n" + situ
        except Exception:
            log.debug("situation", exc_info=True)
    except Exception:
        log.exception("cortex context")
        return None
    m_att = re.match(r"(?i)\W*(?:please\s+)?(?:(?:attach|add|put|link)\s+(?:it|that|this|the (?:file|model|stl)|[\w.-]+\.\w{3,4})\s+(?:to|on|onto)\s+(?:the\s+)?(?P<a>[\w .'-]{2,30}?)(?:'s)?\s+order|(?:i(?:'ve| have)?\s+sent\s+(?:an?\s+|the\s+)?[\w ]{0,12}file,?\s+)?(?:that|this|it)(?:\s+is|'s)?\s+(?:the file\s+)?for\s+(?:an?\s+|the\s+)?(?P<b>[\w .'-]{2,30}?)(?:'s)?\s+order|i(?:'ve| have)?\s+sent\s+(?:an?\s+|the\s+)?[\w ]{0,12}file,?\s+(?:that|which)\s+is\s+for\s+(?:an?\s+|the\s+)?(?P<c>[\w .'-]{2,30}?)(?:'s)?\s+order)\W*$", text or "")
    if m_att:   # "attach it to Bennett's order": onto THAT customer's open order, never a new order (it made one once)
        try:
            from batsy.shop import orderflow

            receipt = orderflow.attach_latest(app, m_att.group("a") or m_att.group("b") or m_att.group("c"))
            return {"text": _speakable(receipt), "tools": [f"orderflow.attach_latest -> {receipt[:60]}"], "spoke": False}
        except Exception:
            log.exception("cortex: attach shortcut")
    if re.search(r"(?i)\bslice\b", text or ""):   # "slice it point one two layer height, three supports, 12 cm tall": the settings go on the file's part
        try:
            from batsy.shop import orderflow

            receipt = orderflow.set_slice(app, text)
            if receipt:
                return {"text": _speakable(receipt), "tools": [f"orderflow.set_slice -> {receipt[:60]}"], "spoke": False}
        except Exception:
            log.exception("cortex: slice settings shortcut")
    m_ord = re.match(r"(?i)\s*(?:please\s+)?slice\s+(?:in\s+|the\s+)?([\w .'-]{2,40}?)(?:'s)?\s+order\W*$", text or "")
    if m_ord:   # "slice Henrita's order": the order's own model, no guessing and no asking which file (the AI kept asking)
        try:
            from batsy import cortex_tools

            mp = cortex_tools._order_model(m_ord.group(1))
            if mp:   # the order's file goes on the slice card, where each model's position (how it lies) is picked
                from batsy import plate

                plate.arrived(app, [mp])
                receipt, ok = (f"{mp.stem.replace('_', ' ')} is on the slice card now: pick how it should sit there, then slice it.", True)
                log.info("cortex: order file %s put on the slice card", mp.name)
                return {"text": _speakable(receipt), "tools": ["plate.arrived -> ok"], "spoke": False}
        except Exception:
            log.exception("cortex: slice order shortcut")
    m_inv = re.match(r"(?i)\W*(?:please\s+)?send\s+(?:the\s+)?([\w .'-]{2,30}?)(?:'s)?\s+(?:(?:in|en|re)?vo\w*|bill)\s+to\s+(?:the\s+)?(?:customer|([\w .'-]{2,30}))\W*$", text or "")
    if m_inv:   # "send Henrita's invoice to Henrita" (the microphone hears "invoice" as "revoice", "envoys"): the order's invoice to its customer
        try:
            from batsy.shop import jobs

            words = {w for w in re.findall(r"[a-z0-9-]{3,}", (m_inv.group(1) + " " + (m_inv.group(2) or "")).lower().replace("'s", "")) if w not in {"the", "order", "for"}}
            for o in sorted(jobs.orders("quote,confirmed,printing,ready,delivered", 300), key=lambda o: o.get("updated") or 0, reverse=True):
                who = ((o.get("customer") or {}).get("name") or "").lower()
                if words and (o.get("code", "").lower() in words or words & set(re.findall(r"[a-z0-9]{3,}", who))):
                    from batsy import shop_tools

                    receipt, ok = shop_tools._run(app, "orders", "send_invoice", {"ref": o["code"], "confirm": False, "extra": ""})
                    log.info("cortex: invoice shortcut %s -> %s", o["code"], str(receipt)[:100])
                    return {"text": _speakable(str(receipt)), "tools": [f"erp_orders send_invoice -> {'ok' if ok else 'FAILED'}: {str(receipt)[:60]}"], "spoke": False}
        except Exception:
            log.exception("cortex: invoice shortcut")
    tools = T.select(text)
    msgs = [{"role": "system", "content": SYSTEM.format(names=names, **info)}, *persona.history(),
            {"role": "user", "content": f"{ctx}\n\n" + (f"{past}\n\n" if past else "") + f"{info['user']}: {text}"
             + (f"\n{BRIEFING}" if world.BRIEF.search(text) else "")}]
    log_t, acted, nudged = [], False, False
    for step in range(MAX_STEPS):
        if abort is not None and abort.is_set():
            return {"text": "", "tools": log_t, "spoke": True}
        if status:
            status("Thinking")
        try:
            content, calls = groq.chat(msgs, tools=T.spec(tools), max_tokens=450, prefer=MODEL)
        except Exception as e:
            log.warning("cortex: groq failed (%s)", e)
            return None if not log_t else {"text": "Something went wrong halfway; check what I did before asking again.",
                                            "tools": log_t, "spoke": False}
        content = _strip(content)
        if not calls:
            asked = persona.is_question(text) and not re.match(r"(?i)(?:please |can you |could you )?(?:mark|log|record|add|set|call|play|slice|print|send|cancel|remind|deliver)", text)
            if not asked and CLAIM.search(content) and not acted and not nudged:
                # it says it did something and nothing ran: back to it once (a chat answer made "Logged the delivery" up)
                nudged = True
                log.info("cortex: unbacked claim %r", content[:80])
                msgs += [{"role": "assistant", "content": content},
                         {"role": "user", "content": "(System: you described an action as done, but no tool ran successfully "
                          "this turn. Call the right tool now, or tell him plainly what you did NOT do.)"}]
                continue
            if not asked and CLAIM.search(content) and not acted:
                content = "I haven't actually done that. " + ("Tell me again and I'll do it properly." if source == "voice" else "")
            elif not asked and log_t and not acted and PROMISE.search(content):
                # a tool failed and it still promises to do it later ("I'll push it when ready"): nothing is queued, so don't say so
                audit.candidate(text, f"promised {content[:60]!r} after a failed tool")
                content = ("I didn't catch what you want me to do, so I haven't done anything. Say it with the name of the thing "
                           "and where it should go.")
            _told(app, content)
            return {"text": _speakable(content), "tools": log_t, "spoke": False}
        msgs.append({"role": "assistant", "content": content, "tool_calls": calls})
        for c in calls:
            name, args = c["function"]["name"], c["function"].get("arguments") or {}
            if status:
                status(f"Running {name.replace('_', ' ')}")
            args = T.fix_args(name, args, text)
            tl0 = T.TOOLS.get(name)
            if tl0 and tl0.needs and name in OUTWARD and not re.search(tl0.needs, text, re.I):
                receipt, ok = (f"Not done: nothing he said asks for {name.replace('_', ' ')}. Don't guess what he wants: "
                               "answer or ask him.", False)
            elif tl0 and tl0.acts and name != "command" and INFO_Q.match(text.strip()) and not re.search(
                    r"\b(?:please|can you|could you|would you|will you)\b", text, re.I):
                receipt, ok = ("Not done: he asked a question, he didn't ask you to do anything. Answer the question from what "
                               "you know.", False)
            else:
                receipt, ok = T.run(app, name, args)
            tl = T.TOOLS.get(name)
            audit.record(text, name, args, receipt, ok, bool(tl and tl.acts))
            if ok and tl and tl.acts:
                acted = True
            log_t.append(f"{name} {str(args)[:70]} -> {'ok' if ok else 'FAILED'}: {receipt[:60]}")
            log.info("cortex tool: %s", log_t[-1])
            msgs.append({"role": "tool", "tool_name": name, "content": receipt[:900]})
            if tl and tl.speaks and ok:  # the expert spoke the answer itself
                return {"text": "", "tools": log_t, "spoke": True}
    return {"text": "I got tangled up on that one; say it again?", "tools": log_t, "spoke": False}
