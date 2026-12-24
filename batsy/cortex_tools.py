"""The hands of Batsy's brain: typed tools over everything it can do, each returning a short receipt.

The brain (cortex.py) decides which to use; a tool does the work through code that already existed and was tested (the
company, calls, slicer, printer, trackers, to-dos), and says exactly what happened. Nothing is "done" unless a tool of
`acts=True` returned ok in this turn: that's how Batsy stops saying "Logged the delivery" when nothing was logged.

  select(text)        the tools worth showing the model for this request (a small list keeps it fast and exact)
  spec(names)         their OpenAI-format schemas
  run(app, name, args)  (receipt text, ok)
"""
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

log = logging.getLogger("batsy.cortex")


@dataclass
class Tool:
    name: str
    desc: str
    params: dict
    required: tuple
    fn: Callable
    tags: str = ""                      # words in a request that call for it
    acts: bool = False                  # changes something (a claim of having done it needs one of these to have run)
    speaks: bool = False                # speaks its own answer (the expert): the turn ends with it
    always: bool = False
    needs: str = ""                     # words his request must contain for this to run (a garbled sentence cancelled a call)


TOOLS: dict[str, Tool] = {}


def tool(name: str, desc: str, params: dict | None = None, required: tuple = (), tags: str = "", acts: bool = False,
         speaks: bool = False, always: bool = False, needs: str = ""):
    def deco(fn):
        TOOLS[name] = Tool(name, desc, params or {}, required, fn, tags, acts, speaks, always, needs)
        return fn
    return deco


def _s(desc: str) -> dict:
    return {"type": "string", "description": desc}


KEEP_DESC = {"action", "when", "which", "preset", "tweaks", "size_mm", "who"}  # (the other params explain themselves)


def spec(names) -> list[dict]:
    """OpenAI-format schemas, trimmed: parameter descriptions only where the name isn't enough (it's most of the cost)."""
    out = []
    for n in names:
        t = TOOLS[n]
        props = {k: ({kk: vv for kk, vv in v.items() if kk != "description"} if k not in KEEP_DESC else v)
                 for k, v in t.params.items()}
        out.append({"type": "function", "function": {"name": t.name, "description": t.desc,
                                                      "parameters": {"type": "object", "properties": props, "required": list(t.required)}}})
    return out


def select(text: str, limit: int = 20) -> list[str]:
    """All of them, always: picking by keyword left "Claude Rehaan and tell him..." without the call tool. Short
    descriptions keep the list around 900 tokens."""
    base = [n for n in TOOLS if not n.startswith("erp_")][:limit]
    from batsy import shop_tools

    if re.search(shop_tools.WORDS, text or "", re.I):  # the DreamForge/ERP tools, only when the request is about the company
        return base + [n for n in TOOLS if n.startswith("erp_")]
    if re.search(r"hackathon|buildathon|devpost|dorahacks|devfolio|unstop|\bctf\b|competition|prize pool", text or "", re.I) and "erp_hackathons" in TOOLS:
        return base + ["erp_hackathons"]  # the hackathon radar is his own, in any chat
    if re.search(r"\bleads?\b|prospect|outreach|potential customers?|instagram dm", text or "", re.I) and "erp_leads" in TOOLS:
        return base + ["erp_leads"]
    if re.search(r"3mf|colou?r (?:print|job|file|quote)|multi.?colou?r|\bp1s\b|bambu|\bams\b|medallion|snooker|karuna", text or "", re.I) and "erp_color" in TOOLS:
        base = base + ["erp_color"]
    if re.search(r"insta(?:gram)?\b.*(?:dms?|inbox|messages?|connected)|\bdms?\b|direct messages?", text or "", re.I) and "erp_instagram" in TOOLS:
        return base + ["erp_instagram"]
    return base


def fix_args(name: str, args: dict, said: str) -> dict:
    """Arguments that carry a time or a count are checked against what he actually said: a model dropped "at 5 pm" and
    would have rung Rehaan at once. What the words say wins over what the model filled in."""
    args = dict(args or {})
    low = (said or "").lower()
    if name == "call_person":
        from batsy import instant, phonecall
        from batsy.learning import norm

        m = phonecall.CALL.match(phonecall.FILLER.sub("", norm(said)).strip())
        clock = f"{m['lead']} {m['mid'] or ''}".strip() if m else ""
        found = instant._when(clock) if clock else None
        if found and not re.search(r"\d|noon|tomorrow|tonight|morning|evening|afternoon|monday|tuesday|wednesday|thursday|"
                                   r"friday|saturday|sunday", str(args.get("when") or ""), re.I):
            args["when"] = clock
        elif not found and re.fullmatch(r"(?i)now|right now|immediately|asap|", str(args.get("when") or "").strip()):
            args["when"] = ""
    if name == "slice_model" and not args.get("size_mm"):
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:mm|millimet\w*)\b", low)
        if m and re.search(r"\b(?:resize|scale|shrink|make it|size)\b", low):
            args["size_mm"] = float(m.group(1))
    if name == "slice_model" and not args.get("copies"):
        m = re.search(r"\b(?:slice|print|make)\s+(\d{1,2}|two|three|four|five|six)\b(?! ?mm)", low)
        words = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
        if m:
            args["copies"] = words.get(m.group(1)) or int(m.group(1))
    return args


def run(app, name: str, args: dict) -> tuple[str, bool]:
    t = TOOLS.get(name)
    if t is None:
        return f"No tool called {name}.", False
    try:
        out = t.fn(app, **{k: v for k, v in (args or {}).items() if k in t.params})
    except TypeError as e:
        return f"{name} needs different arguments ({e}).", False
    except Exception as e:
        log.exception("tool %s", name)
        return f"{name} failed: {e}", False
    if isinstance(out, tuple):
        return str(out[0]), bool(out[1])
    return str(out), True


# --- the reflexes: the old pattern handlers, reached with a clean command --------------------------------------------
def _legacy(app, text: str) -> tuple[bool, str]:
    """Run a command through Batsy's existing handlers (lights, music, volume, files, system, 40 more), catching
    what they say instead of speaking it."""
    said, old = [], app._reply
    app._reply = lambda t, *a, **k: said.append(t)
    try:
        handled = app.local_command(text)
    finally:
        app._reply = old
    return bool(handled), " ".join(said).strip()


@tool("command", "Run an everyday command by its plain words: music, volume, lights, files, inbox, system status, camera, timers, notes, browser. For what the other tools don't cover. E.g. 'play some jazz', 'turn the light off', 'volume to 40'.",
      {"text": _s("the command, in plain words")}, ("text",),
      tags=r"play|pause|next|skip|song|music|volume|louder|quieter|light|lamp|open|close|file|inbox|sent|battery|cpu|"
           r"memory|wifi|screen|camera|timer|note|brain|browser|spotify|speaker|mute|restart|shut|brightness|night",
      acts=True, always=True)
def t_command(app, text: str):
    from batsy.learning import norm

    handled, said = _legacy(app, text)
    if handled:
        return said or "Done.", True
    return f"No command matched '{text}'.", False


# --- the company --------------------------------------------------------------------------------------------------------
@tool("self_report", "Batsy's own state: how it is (health), what it knows about him (facts), or what it did lately (actions, failures). Read-only.",
      {"what": _s("health | knows | did")}, ("what",),
      tags=r"how are you|are you ok|are you well|what do you know|what did you do|what have you done|remember about me|your health|your status|did you (?:do|fail)")
def t_self_report(app, what: str):
    from batsy import audit, health, memory_learn
    from batsy.memory_store import get_store

    w = (what or "").lower()
    if w.startswith("know") or "fact" in w:
        f = memory_learn.facts(get_store())
        return ("I know: " + "; ".join(x["fact"] for x in f[:8]) + (f" (and {len(f) - 8} more)" if len(f) > 8 else "")) if f else \
            "I haven't learned anything lasting about you yet."
    if w.startswith("did") or "action" in w:
        a = audit.recent(6)
        return "; ".join(f"{x['tool'].replace('_', ' ')} {'ok' if x['ok'] else 'FAILED'} ({x['receipt'][:50]})" for x in a) or "Nothing lately."
    return health.say(app)


@tool("company_orders", "The company right now: orders ready to deliver, printing, quoted, who owes what, profit.",
      tags=r"order|orders|company|deliver|ready|owe|owed|paid|quote|price|profit|customer|invoice|rehaan|karan|clamp|wedge|probe|bridge")
def t_orders(app):
    from batsy import world

    return "\n".join(world._company(app)) or "No orders."


@tool("company_deliver", "Mark an order delivered. Which: an order's name, a customer ('Rehaan's order') or 'all'. If ambiguous the receipt lists choices: ask him.",
      {"which": _s("order name, customer, or 'all'")}, ("which",), tags=r"deliver|delivered|handed|gave|dropped off", acts=True, needs=r"deliver|handed|hand over|gave|dropped|picked up|collected|took|received|got it|reached")
def t_deliver(app, which: str):
    from batsy.learning import norm
    from batsy.shop import voice

    said = voice.deliver(app, norm(f"{which} was delivered"))
    if not said:
        return f"Couldn't read '{which}' as an order.", False
    return said, said.startswith("Marked")


@tool("company_paid", "Record a payment received ('Rehaan paid 60'). Without an amount, the whole of what's owed.",
      {"who": _s("customer or order"), "amount": {"type": "number"}}, ("who",), tags=r"paid|payment|pay|owes|received", acts=True, needs=r"paid|pay|payment|received|gave me|owes?|settled")
def t_paid(app, who: str, amount: float = 0):
    from rapidfuzz import fuzz

    from batsy.shop import db, jobs, voice

    rows = db.q("SELECT o.id, o.title, o.price, o.price_override, o.paid, o.status, c.name AS cust FROM orders o "
                "LEFT JOIN customers c ON c.id = o.customer_id WHERE o.status != 'cancelled'")
    cand = [r for r in rows if ((r["cust"] or "x").split()[0].lower() in who.lower()
                                or fuzz.token_set_ratio(voice._key(who, r["cust"] or ""), voice._key(r["title"], r["cust"] or "")) >= 80)
            and (r["price_override"] if r["price_override"] is not None else r["price"] or 0) > (r["paid"] or 0)]
    if not cand:
        return f"Nothing is owed that matches {who}.", False
    if len(cand) > 1 and not (amount and len(cand) == 1):
        return "Which one? Owed: " + "; ".join(f"{r['title']} ({r['cust']}) ₹{round((r['price_override'] if r['price_override'] is not None else r['price'] or 0) - (r['paid'] or 0))}" for r in cand), False
    r = cand[0]
    owed = (r["price_override"] if r["price_override"] is not None else r["price"] or 0) - (r["paid"] or 0)
    jobs.edit_order(r["id"], "Jonathan", paid=(r["paid"] or 0) + (amount or owed))
    left = max(0, owed - (amount or owed))
    return f"Recorded ₹{round(amount or owed)} paid for {r['title']}" + (f"; ₹{round(left)} still owed." if left else "; paid in full."), True


@tool("company_quote", "Set the price (₹) of an order.", {"order": _s("the order's name"), "price": {"type": "number"}},
      ("order", "price"), tags=r"quote|price|charge|cost|rupees|₹", acts=True, needs=r"quote|court|price|charge|cost|rupees|₹|\\brs\\b|sell|set |hundred|thousand")
def t_quote(app, order: str, price: float):
    from batsy.learning import norm
    from batsy.shop import voice

    try:   # a customer's open order by name or code ("Henrita", "PD-2612-008"): its price is set directly (voice is the owner)
        from batsy.shop import jobs

        words = {w for w in re.findall(r"[a-z0-9-]{3,}", (order or "").lower().replace("'s", "")) if w not in {"order", "the", "for"}}
        for o in sorted(jobs.orders("quote,confirmed,printing,ready", 300), key=lambda o: o.get("updated") or 0, reverse=True):
            who = ((o.get("customer") or {}).get("name") or "").lower()
            if words and (o.get("code", "").lower() in words or words & set(re.findall(r"[a-z0-9]{3,}", who))):
                jobs.edit_order(o["id"], "Jonathan", price_override=float(price))
                return f"Quoted {o['code']} at ₹{int(price)}.", True
    except Exception:
        log.exception("cortex: quote order by name")
    said = voice.set_price(app, norm(f"quote {order} at {int(price)} rupees"))
    return (said or f"I couldn't find an order called {order}."), bool(said and said.startswith("Quoted"))


@tool("company_add", "Add a model, or what Rehaan/Karan sent, or the latest slice or print, to the company as an order.",
      {"what": _s("a model name, 'the latest slice', 'the latest print', or 'what Rehaan sent'")}, ("what",),
      tags=r"add .*company|company order|new order|make an order", acts=True, needs=r"add|put|make|order|company|job")
def t_company_add(app, what: str):
    from batsy.learning import norm
    from batsy.shop import orderflow, voice

    if orderflow.customer_in(what):  # "this file for Bennett": a customer with an open order is named: it goes on THAT order, never a new one
        who = orderflow.customer_in(what)["customer"]
        return orderflow.attach_latest(app, who), True
    said = voice.handle(app, norm(f"add {what} to the company"))
    return (said or "I couldn't add that."), bool(said and said.lower().startswith("added"))


# --- calls ------------------------------------------------------------------------------------------------------------
@tool("call_person", "Phone someone now or at a time and say or ask something as Jonathan's assistant. Names: the phone's contacts or earlier calls.",
      {"who": _s("name, a number, or 'me'"), "message": _s("what to say or ask, e.g. 'ask if he is coming tomorrow'"),
       "when": _s("optional, e.g. 'at 5 pm' or 'tomorrow at nine'")}, ("who",),
      tags=r"call|phone|ring|dial|callback", acts=True, needs=r"call|phone|ring|dial|tell|ask|let .* know|message|contact|claude|callback|speak to|talk to")
def t_call(app, who: str, message: str = "", when: str = ""):
    from batsy import phonecall
    from batsy.learning import norm

    text = norm(f"{when} call {who}" + (f" and {message}" if message else "")).strip()
    said = phonecall.handle(app, text)
    return (said or f"I couldn't place a call to {who}."), bool(said and re.match(r"(?:Calling|Okay, I'll call)", said))


@tool("call_cancel", "Cancel a scheduled call (to move it: cancel, then schedule the new time with call_person).",
      {"who": _s("whose call, or empty for all")}, tags=r"cancel|don't call|never mind the call|move the call|reschedule|call to|take it off|replied|answered|remove|drop", acts=True, needs=r"cancel|don'?t call|do not call|never ?mind|scrap|forget|skip|move|reschedule|postpone|instead|change|stop the call|take (?:it|him|her|that|them) off|remove|drop|replied|answered|already (?:told|texted|called|replied)")
def t_call_cancel(app, who: str = ""):
    from batsy import phonecall

    gone = phonecall.cancel_scheduled(who)
    waiting = phonecall._followups()  # "take it off": a caller's question he's already answered
    keep = [f for f in waiting if who and who.lower().split()[0] not in (f["name"] or f["num"]).lower()] if who else []
    if len(keep) != len(waiting):
        phonecall._save_followups(keep)
        dropped = [f["name"] or f["num"] for f in waiting if f not in keep]
        if not gone:
            return "Dropped the question waiting from " + ", ".join(dropped) + ".", True
    if not gone:
        return f"No scheduled call{' to ' + who if who else ''}.", False
    return "Cancelled: " + "; ".join(f"{c['name'] or c['num']} {phonecall._say_time(__import__('datetime').datetime.fromtimestamp(c['t']))}"
                                     for c in gone), True


@tool("calls_pending", "Scheduled calls, callers waiting for an answer, and the last call's summary.",
      tags=r"call|called|rang|phone|callback|scheduled")
def t_calls(app):
    from batsy import world

    return "\n".join(world._calls(app)) or "No calls scheduled or waiting."


# --- 3D printing --------------------------------------------------------------------------------------------------------
def _order_model(name: str) -> Path | None:
    """The model file of the open order a customer name, order code or title word points to; None when no order fits."""
    try:
        from batsy.shop import db, jobs

        words = {w for w in re.findall(r"[a-z0-9-]{3,}", name.lower().replace("'s", "")) if w not in {"order", "orders", "the", "for", "with", "slice", "file", "model"}}
        if not words:
            return None
        for o in sorted(jobs.orders("quote,confirmed,printing,ready", 300), key=lambda o: o.get("updated") or 0, reverse=True):
            who = ((o.get("customer") or {}).get("name") or "").lower()
            if o.get("code", "").lower() in words or words & set(re.findall(r"[a-z0-9]{3,}", who)):
                for part in db.q("SELECT file FROM parts WHERE order_id = ? ORDER BY id", (o["id"],)):
                    if part.get("file") and Path(part["file"]).is_file():
                        return Path(part["file"])
    except Exception:
        log.exception("cortex: order model")
    return None


def _model_path(app, name: str) -> Path | None:
    from batsy import focus, slicer
    from batsy.learning import norm

    if name and name.startswith("/") and Path(name).is_file():  # a file path (a piece Batsy just cut)
        return Path(name)
    if name and not re.fullmatch(r"(?:it|this|that|the (?:file|model|stl|3mf|piece|part)|that file|this file)", name.lower()):
        mine = _order_model(name)  # "Megha's order": the model on that customer's order
        if mine:
            return mine
        p = slicer._named_model(norm(name)) or slicer.resolve_model(norm(name))
        if p:
            return Path(p)
    got = focus.resolve(app, "model")
    return Path(got[1]["path"]) if got and got[1].get("path") else None


@tool("slice_model", "Slice a 3D model to G-code. Defaults: the model being talked about, the last preset, as-sent position. Handles 3MF. Runs in the background and announces when done. A customer's ORDER counts as a model: for 'slice Megha's order' or 'slice PD-2612-007' call this at once with model = 'Megha' or the order code (it finds the order's file); never ask which file for an order, and never ask when the model was named.",
      {"model": _s("a file name, a customer's name or order code (the order's model file is used), or empty for the current one"), "preset": _s("fast, nicee (default) or fineeee (highest quality)"),
       "size_mm": {"type": "number", "description": "scale so the longest side is this many mm"},
       "copies": {"type": "integer", "description": "how many on one plate"},
       "tweaks": _s("anything else in words: 'lower brim', 'no supports', 'layer height 0.12'")},
      tags=r"slice|reslice|slicing|resize|scale|shrink|enlarge|brim|support|copies|preset|quality", acts=True, needs=r"slice|slic|slides?\b|\border\b|resize|scale|shrink|enlarge|print|copies|brim|support|quality|preset|layer|gcode|g-code|reslice|\d\s*(?:mm|cm)\b|\b(?:height|tall|taller|bigger|smaller|size|of them|sent (?:a|the|you) file|just sent)\b")
def t_slice(app, model: str = "", preset: str = "", size_mm: float = 0, copies: int = 1, tweaks: str = ""):
    from batsy import printagent, slicer

    path = _model_path(app, model)
    if path is None:
        return "I don't know which model. Send one, or say its name.", False
    named = set(re.findall(r"[a-z0-9]{4,}", (model or "").lower())) - {"this", "that", "current", "last", "latest", "model", "file", "print",
                                                                      "slice", "again", "same", "just", "sent", "the"}
    if named and path != _order_model(model) and not any(w in re.sub(r"[^a-z0-9]", "", path.stem.lower()) for w in named):
        # a name that matches no file ('megha') used to fall back to the last model (it sliced the Hulk): say so instead
        return (f"I have no model file called '{model}'. If that's a customer's order, its model is sliced when the order is confirmed; "
                f"otherwise say the file's name, or send the file."), False
    if getattr(app, "_slicing", False) or slicer._busy.locked():
        return "I'm already slicing one; give me a minute.", False
    last = printagent.recall() or {}
    proc = preset.strip().lower() or last.get("process") or slicer.settings().get("default", slicer.DEFAULT_PROCESS)
    try:
        ms = slicer.usable([path])
        if size_mm:
            ms[0], _ = slicer.resize(ms[0], float(size_mm), "mm", None)
        ms = ms * max(1, min(12, int(copies or 1)))
        said = f"{preset} {tweaks} {getattr(app, 'turn_text', '')}".lower().replace("-", "")  # the AI shortened "fast-belts" to "fast": the longest preset named wins
        longer = next((x for x in sorted(slicer.processes(), key=len, reverse=True)
                       if re.search(rf"\b{slicer._name_re(x)}\b", said)), None)
        name, pfile = slicer._process_file(longer or proc)
        base = {**slicer.flatten(__import__("json").loads(pfile.read_text()), "process")}
        overrides, _notes = slicer.plan(tweaks, base) if tweaks else ({}, [])
    except Exception as e:
        return f"I couldn't prepare that: {e}", False

    def work():
        app._slicing = True
        try:
            with slicer._busy:
                r = slicer.slice_model(ms[0], name, overrides, "custom" if overrides else "", others=ms[1:])
            app.slice_last = {"model": str(ms[0]), "process": name, "overrides": overrides, "result": r,
                              "models": [str(m) for m in ms]}
            printagent.remember({"model": str(ms[0]), "process": name, "overrides": overrides, "result": r,
                                 "others": [str(m) for m in ms[1:]]})
            try:
                from batsy import plate, vault_capture

                plate.done(ms)
                vault_capture.sliced(r, str(ms[0]))
                slicer.show_3d(app)  # the slicing in 3D, as the old path did
            except Exception:
                log.debug("slice extras", exc_info=True)
            app.announce(slicer.describe(ms[0], r))
        except Exception as e:
            app.announce(f"The slice failed: {e}")
        finally:
            app._slicing = False

    threading.Thread(target=work, daemon=True, name="slicing").start()
    what = ms[0].stem.replace("_", " ")
    return (f"Slicing {what}" + (f" ×{len(ms)}" if len(ms) > 1 else "") + f" with {name}"
            + (f" at {size_mm:g} mm" if size_mm else "") + ". I'll announce it when it's done."), True


@tool("cut_model", "Cut a 3D model flat at a height and keep one part, then slice it (the way to reprint only the top of a print that failed or shifted, or to print a tall piece in sections). 'Cut the bottom 20 cm off and keep the top' = remove_mm 200, keep top. 'Keep the bottom 50 mm' = remove_mm 50, keep bottom is NOT it: for keep bottom give mm = the height to keep. The cut face lies flat on the bed. Say how tall the model is when the cut would leave a tiny piece, and what the cut piece is (size, base). Slicing it matches what the printed part used: layer height of the first print (say 'layer height 0.2' in tweaks), supports for overhangs ('supports'), 'light' for less filament. Never starts a print.",
      {"model": _s("name, or empty for the current one"), "mm": {"type": "number", "description": "the height of the cut, in mm from the bed (keep top: how much to remove from the bottom; keep bottom: how much to keep)"},
       "keep": _s("top (default) | bottom"), "slice": {"type": "boolean", "description": "slice the cut piece afterwards (default true)"},
       "preset": _s("preset for the slice, empty = the last one"),
       "tweaks": _s("'supports', 'light', 'layer height 0.2', 'wider brim' ...")},
      ("mm",), tags=r"cut|chop|trim|saw|split|section|sections|top part|bottom part|keep the top|keep the bottom|remove the bottom|reprint (?:only )?the top",
      acts=True, needs=r"cut|chop|trim|split|section|keep the (?:top|bottom)|remove the (?:bottom|top)|reprint")
def t_cut(app, mm: float = 0, keep: str = "top", model: str = "", slice: bool = True, preset: str = "", tweaks: str = ""):
    from batsy import slicer

    path = _model_path(app, model)
    if path is None:
        return "I don't know which model. Send one, or say its name.", False
    if not mm:
        return "Cut at what height? Say how many millimetres (or centimetres) from the bed.", False
    try:
        out, said = slicer.cut(path, float(mm), keep)
    except Exception as e:
        return f"I couldn't cut it: {e}", False
    if not slice:
        return said + f". Saved as {out.name}.", True
    receipt, ok = t_slice(app, model=str(out), preset=preset, tweaks=tweaks)
    return said + ". " + receipt, ok


@tool("split_model", "Split a 3D file that holds several separate pieces into one model per piece, and slice them all together on one bed, each laid out by the slicer. 'Split that into separate models and put them on the bed' / 'slice each piece'. The file just sent is the default. Never starts a print.",
      {"model": _s("name, or empty for the file just sent / being talked about"), "preset": _s("fast, nicee (default) or fineeee"),
       "tweaks": _s("anything else in words: 'supports', 'layer height 0.12'"), "slice": {"type": "boolean", "description": "slice them afterwards (default true)"}},
      tags=r"split|separate|each piece|individual|pieces|parts|apart|bed|plate|arrange", acts=True,
      needs=r"split|separate|each (?:piece|part)|individual|apart|pieces")
def t_split(app, model: str = "", preset: str = "", tweaks: str = "", slice: bool = True):
    from batsy import printagent, slicer

    path = _model_path(app, model)
    if path is None:
        return "I don't know which model. Send one, or say its name.", False
    try:
        files, said = slicer.split(path)
    except Exception as e:
        return f"I couldn't split it: {e}", False
    if len(files) < 2 or not slice:
        return said + ("." if not slice else ", so I left it as it is."), len(files) > 1
    if getattr(app, "_slicing", False) or slicer._busy.locked():
        return said + ". Saved each piece next to the file, but I'm already slicing one; ask me again in a minute.", True
    last = printagent.recall() or {}
    proc = preset.strip().lower() or last.get("process") or slicer.settings().get("default", slicer.DEFAULT_PROCESS)
    try:
        name, pfile = slicer._process_file(proc)
        base = {**slicer.flatten(__import__("json").loads(pfile.read_text()), "process")}
        overrides, _n = slicer.plan(tweaks, base) if tweaks else ({}, [])
    except Exception as e:
        return said + f". Saved the pieces, but I couldn't prepare the slice: {e}", True
    ms = files

    def work():
        app._slicing = True
        try:
            with slicer._busy:
                r = slicer.slice_model(ms[0], name, overrides, "custom" if overrides else "", others=ms[1:])
            app.slice_last = {"model": str(ms[0]), "process": name, "overrides": overrides, "result": r, "models": [str(m) for m in ms]}
            printagent.remember({"model": str(ms[0]), "process": name, "overrides": overrides, "result": r, "others": [str(m) for m in ms[1:]]})
            try:
                from batsy import plate

                plate.done(ms)
                slicer.show_3d(app)
            except Exception:
                log.debug("split slice extras", exc_info=True)
            app.announce(slicer.describe(ms[0], r))
        except Exception as e:
            app.announce(f"The slice failed: {e}")
        finally:
            app._slicing = False

    threading.Thread(target=work, daemon=True, name="slicing").start()
    return said + f". Slicing all {len(files)} together on one bed with {name}; I'll announce when it's done. I won't start the print.", True


@tool("printer", "The 3D printer: status, start the latest slice (asks if the bed is clear), pause, resume, stop, preheat.", {"action": _s("status | start | pause | resume | stop | preheat")}, ("action",),
      tags=r"print|printer|printing|nozzle|bed|pause|resume|cancel|stop the print|preheat|filament|how long", acts=True)
def t_printer(app, action: str):
    from batsy import context
    from batsy.learning import norm

    a = action.lower().strip()
    if a == "status":
        from batsy import focus

        lines = context._printer(app)
        if not lines:  # (no live printer object: the status file the HP streams)
            pr = focus._print()
            lines = [f"Print: {pr[1]}, {pr[3]} ({focus._ago(pr[2])})."] if pr else ["No print is running."]
        return "\n".join(lines), True
    text = {"start": "print it", "pause": "pause the print", "resume": "resume the print", "stop": "stop the print",
            "preheat": "preheat the printer"}.get(a)
    if not text:
        return f"Unknown printer action {action}.", False
    handled, said = _legacy(app, norm(text))
    return (said or "Done."), handled


# --- trackers, to-dos, mail, memory ---------------------------------------------------------------------------------------
@tool("led_lamp", "The colourful LED / neon strip lamp (Bluetooth, NOT the room light or the printer light): on, off, any colour, brightness, "
      "moods (sunset, ocean, forest, fire, aurora, romantic, relax, focus, reading, movie, sleep, candle, gaming), the slow colour drift (its default), "
      "its speed, or one of 110 built-in effects. For ANY colour or feeling described in words (a colour of a thing, a mood), work out the colour yourself and pass it as hex.",
      {"command": _s("plain words: 'red', 'off', 'sunset', 'effect 12', '30 percent', 'next effect', 'slower', 'slow colours', 'surprise me'"),
       "hex": _s("optional: an exact colour as #rrggbb when the request describes a colour or a thing (e.g. 'the colour of the sea at night' -> #0a2a6b)")},
      ("command",), tags=r"led|neon|strip|lamp|colou?r|effect|rainbow|party|mood|ambient|glow|vibe|feel", acts=True)
def t_led_lamp(app, command: str, hex: str = ""):
    import re as _re

    from batsy import ledlamp

    m = _re.fullmatch(r"#?([0-9a-fA-F]{6})", (hex or "").strip())
    if m:
        h = m.group(1)
        err = ledlamp.set_colour(app.cfg, tuple(int(h[k:k + 2], 16) for k in (0, 2, 4)))
        return (f"The LED lamp didn't answer: {err}" if err else f"LED lamp set to #{h}."), True
    said = ledlamp.handle(app, "led lamp " + command.lower().strip())
    return (said or f"I couldn't turn '{command}' into something the LED lamp does. Try a colour, a mood, on/off, a brightness, or an effect number."), bool(said)


@tool("web_research", "The research Jonathan runs on the Research page of the Batsy website and phone app (a topic Claude searched the web for: a report with a summary, findings, open questions, next steps and sources). Use it for 'how is the research on rats', 'what did we find about X', 'what's still open', 'next steps'. query = words from the topic (empty = list them all).",
      {"query": _s("words from the research topic; empty = list every research"), "part": _s("summary | findings | open | next | sources | all (default summary)")},
      (), tags=r"research|findings?|report|rats?|what did we find|open questions|next steps")
def t_web_research(app, query: str = "", part: str = ""):
    import json as _j
    import re as _re

    from batsy import web

    rows = web._q("SELECT id, topic, status, data, done FROM research WHERE who = ? ORDER BY id DESC LIMIT 50", ("jonathan",)) or []
    if not rows:
        return "There's no research on the Research page yet.", True
    words = [w for w in _re.findall(r"[a-z0-9]{3,}", (query or "").lower()) if w not in ("the", "research", "about", "how", "was", "our")]
    pick = [r for r in rows if not words or any(w in (r["topic"] or "").lower() or w[:-1] in (r["topic"] or "").lower() for w in words)]
    if not pick:
        return "No research on that. I have: " + "; ".join(r["topic"] for r in rows[:6]) + ".", True
    if not words and len(pick) > 1:
        return "Research: " + "; ".join(f"{r['topic']} ({r['status']})" for r in pick[:8]) + ".", True
    r = pick[0]
    if r["status"] != "done":
        return f"The research on {r['topic']} is {r['status']}: not finished yet.", True
    d = _j.loads(r["data"] or "{}")
    part = (part or "summary").lower()
    fl = lambda items, k: "; ".join((f.get(k) if isinstance(f, dict) else str(f))[:160] for f in items[:6])
    out = {"summary": d.get("summary", ""), "findings": fl(d.get("findings") or [], "text") or fl(d.get("findings") or [], "title"),
           "open": "; ".join(map(str, (d.get("open_questions") or [])[:6])), "next": "; ".join(map(str, (d.get("next_steps") or [])[:6])),
           "sources": f"{len(d.get('sources') or [])} sources"}
    if part == "all":
        return f"{d.get('title') or r['topic']}. " + " ".join(f"{k.capitalize()}: {v}" for k, v in out.items() if v), True
    return f"{d.get('title') or r['topic']}: {out.get(part) or out['summary'] or 'no report yet'}", True


@tool("company_info", "What DreamForge is and does: its services (3D printing, CAD, custom software, AI and automation, electronics), the software process and handover, how to introduce the company, and the team. Use it for 'what do we do', 'how do we describe the software service', or before drafting outreach.",
      {"part": _s("empty = everything, or 'software' for just the software service")}, (),
      tags=r"company|dreamforge|what do we (?:do|offer)|our services|about us|software service|introduce us|outreach")
def t_company_info(app, part: str = ""):
    from batsy.shop import company

    t = company.profile()
    if part.lower().startswith("soft") and "## Software service" in t:
        t = "## Software service" + t.split("## Software service")[1].split("\n## ")[0]
    return t or "No company profile written yet.", bool(t)


@tool("client_project", "The software projects DreamForge builds for clients (StanChem). Learn a document or text for a project (so Batsy understands it and can answer the client in their WhatsApp group), show the project brief, or show what the client asked for and what the team decided. Learn = a received file (give its name) or pasted text.",
      {"action": _s("learn | brief | requests"), "project": _s("the project/client name, e.g. StanChem"),
       "text": _s("for learn: the text to keep (pasted context or requirements)"), "file": _s("for learn: the name of a file that was sent to Batsy (a PDF, Word or text file)"),
       "internal": _s("yes if it is for the team only and must never be repeated to the client")},
      ("action", "project"), tags=r"stanchem|client|project|requirements?|spec|brief|scope|software", acts=True)
def t_client_project(app, action: str, project: str, text: str = "", file: str = "", internal: str = ""):
    from pathlib import Path as _P

    from batsy.shop import clientproject as cp, whatsapp

    g = next((g for g in whatsapp.groups().values() if g.get("project", "").lower() == project.lower() or g["slug"] == project.lower()), None)
    if not g:
        return f"I don't have a client project called {project}.", False
    slug, proj = g["slug"], g.get("project", project)
    if action == "brief":
        return cp.brief(slug, internal=True) or f"No brief for {proj} yet: give me its documents or text first.", True
    if action == "requests":
        return cp.log_text(slug) or f"Nothing logged for {proj} yet.", True
    if action != "learn":
        return "Learn, brief or requests.", False
    shared = internal.lower() not in ("yes", "true", "1")
    if file:
        from batsy import docs

        found = [p for p in docs.recent_files(limit=80) if file.lower() in p.name.lower()]
        if not found:
            return f"I can't find a file called {file}.", False
        r = cp.add_file(slug, found[0], app.cfg.get("user.name") or "Jonathan", shared, proj, wait=True)
    elif text:
        r = cp.add(slug, "Note", text, app.cfg.get("user.name") or "Jonathan", shared, proj, wait=True)
    else:
        return "Give me the text or the file to learn.", False
    return r["say"] + (f" The {proj} brief is updated." if r["ok"] else ""), r["ok"]


@tool("tracker", "Things he keeps track of (a job or university application, a course, a project): their deadlines; start or stop tracking one. NOT for hackathons: those are on the hackathon radar (erp_hackathons: watch list).", {"action": _s("status | add | stop"), "name": _s("what it's called")}, ("action", "name"),
      tags=r"track|deadline|application|hackathon|due|submit|apply|registration|round", acts=True, needs=r"track|watch|follow|deadline|application|due|monitor|keep an eye")
def t_tracker(app, action: str, name: str):
    from batsy import tracker
    from batsy.learning import norm

    text = {"status": f"when is the {name} deadline", "add": f"keep track of {name}", "stop": f"stop tracking {name}"}.get(action.lower())
    if not text:
        return f"Unknown tracker action {action}.", False
    said = tracker.handle(app, norm(text))
    return (said or f"I'm not tracking anything called {name}."), bool(said) and action.lower() == "status" or bool(said)


@tool("reminder", "Set a reminder or a to-do for a time ('remind me to take the clamps to college at 12:30').",
      {"what": _s("the thing"), "when": _s("when: 'at 5 pm', 'tomorrow morning'")}, ("what",),
      tags=r"remind|reminder|todo|to-do|alarm|later|tomorrow at|at \d", acts=True, needs=r"remind|reminder|remember to|forget|alarm|timer")
def t_reminder(app, what: str, when: str = ""):
    from batsy.learning import norm

    handled, said = _legacy(app, norm(f"remind me to {what} {when}".strip()))
    return (said or "Done."), handled


@tool("agenda", "Jonathan's to-dos and what's coming up this week.", tags=r"to-?do|today|tomorrow|plan|schedule|week|busy|free|agenda|coming up|have to")
def t_agenda(app):
    from batsy import context

    return "\n".join(context._todo()) or "Nothing on the list."


@tool("mail", "Important recent email (what it says, deadlines in it).", tags=r"mail|email|inbox|reply|replied|result|message from")
def t_mail(app):
    from batsy import context

    return "\n".join(context._mail()) or "No important mail."


@tool("mail_link", "Open a link from an email in the browser on his Mac (or the laptop): 'download the certificate', 'open the apply link from "
      "the Rubrik email', 'open the dashboard link'. Finds the email by what it is about, takes the button or link that fits, and opens it "
      "there so he can sign in or download. Use this instead of asking him for a folder or link.",
      {"about": _s("what the email is about: a word or two from its subject or sender (certificate, Rubrik, Scaler)"),
       "link": _s("which link in it, if said: certificate, apply, dashboard, download (optional)"),
       "device": _s("mac or laptop (default: the Mac if its app is running)")},
      ("about",), tags=r"certificate|link|download|apply|open.*(?:email|mail)|(?:email|mail).*open", acts=True,
      needs=r"(?i)certificate|link|download|apply|open|button")
def t_mail_link(app, about: str, link: str = "", device: str = ""):
    import base64
    import html as _html
    import re as _re

    from batsy import mail, macapi

    words = [w for w in _re.findall(r"[a-z0-9]+", (about or "").lower()) if len(w) > 2 and w not in {"the", "email", "mail", "from", "that"}]
    if not words:
        return "Which email? Give me a word from its subject or sender.", False
    db = mail._db()
    row = None
    for r in db.execute("SELECT id, account, subject, sender, body FROM mail ORDER BY t DESC LIMIT 300"):
        hay = f"{r['subject']} {r['sender']} {(r['body'] or '')[:400]}".lower()
        if all(w in hay for w in words):
            row = r
            break
    if not row:
        return f"I don't see a recent email about {about}.", False
    msg = mail._service(row["account"]).users().messages().get(userId="me", id=row["id"], format="full").execute()
    links = []

    def walk(part):
        data = (part.get("body") or {}).get("data")
        if data and part.get("mimeType") == "text/html":
            t = base64.urlsafe_b64decode(data + "==").decode("utf8", "ignore")
            for a in _re.finditer(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', t, _re.S):
                text = _re.sub(r"<[^>]+>", " ", a.group(2))
                text = " ".join(_html.unescape(text).split())
                url = _html.unescape(a.group(1))
                if text and url.startswith("http") and not _re.search(r"unsubscribe|preferences|privacy|view in browser|resubscribe", text + url, _re.I):
                    links.append((text, url))
        for q in part.get("parts") or []:
            walk(q)

    walk(msg["payload"])
    if not links:
        return f"The email '{row['subject']}' has no link to open.", False
    want = [w for w in _re.findall(r"[a-z]+", (link or about or "").lower()) if len(w) > 3]
    best = next((l for l in links if any(w in l[0].lower() for w in want)), None) or \
        next((l for l in links if _re.search(r"download|certificate|apply|dashboard|view|open|register|join|claim", l[0], _re.I)), None) or links[0]
    dev = device if device and macapi.online(device) else macapi.pick("mac")
    if not dev or not macapi.send("open", dev, url=best[1]):
        return "The Batsy app isn't running on the Mac, so I can't open it there.", False
    return f"Opened '{best[0]}' from the email '{row['subject']}' in the browser on your {macapi.name(dev)}. (It may ask you to sign in first.)", True


@tool("read_page", "READ a public web page someone shared (an Instagram post or reel link, an event page, an article): returns what it says "
      "(caption, dates, place, how to register). Use it for 'get info about this' when a link came with it. Instagram share links "
      "(/share/...) work too. No sign-in is used: a page that needs one says so.",
      {"url": _s("the link")}, ("url",), tags=r"https?://|link|page|post|reel|info about this|get info|read this|what is this",
      needs=r"(?i)https?://|link|page|post|reel|info|this")
def t_read_page(app, url: str):
    import re as _re
    import urllib.request

    from batsy import webread

    url = (url or "").strip().split()[0] if (url or "").strip() else ""
    if not _re.match(r"https?://", url):
        return "I need the link itself.", False
    try:
        if _re.search(r"instagram\.com/(?:share|s)/", url):  # a share link: where it points is the post
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            url = urllib.request.urlopen(req, timeout=15).geturl().split("?")[0]
        text = webread.render(url, limit=6000)
    except Exception as e:
        return f"I couldn't open that page: {str(e)[:120]}", False
    text = _re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links keep their words, lose the addresses
    text = _re.sub(r"\s+", " ", text).strip()
    if not text or _re.search(r"log in to continue|sign in to continue", text[:400], _re.I):
        return f"{url} needs a sign-in, so I can't read it.", False
    return f"{url}\n{text[:3500]}", True


@tool("recall", "Search what Jonathan and Batsy talked about before (days or weeks ago).", {"query": _s("what to look for")},
      ("query",), tags=r"remember|recall|last time|before|earlier|yesterday|days? ago|did i|what did|we (?:talked|spoke)|you (?:said|told)")
def t_recall(app, query: str):
    from batsy import persona

    return persona.recall(query) or "I don't have anything about that.", True


@tool("remember", "Keep a fact about Jonathan or his world for later ('Rehaan's college is Saveetha').",
      {"fact": _s("the fact, in one sentence")}, ("fact",), tags=r"remember that|note that|keep in mind|don't forget", acts=True, needs=r"remember|note|keep in mind|forget|fyi|for your info|so you know")
def t_remember(app, fact: str):
    from batsy.memory_store import get_store

    try:
        get_store().add_fact(fact[:300])
    except Exception as e:
        return f"I couldn't save that: {e}", False
    return "Saved.", True


# --- the expert -------------------------------------------------------------------------------------------------------------
@tool("ask_claude", "THE EXPERT. Hand over ONLY something new or hard that none of your tools can do: writing or fixing "
      "code, a design, deep multi-step research, analysing a document or an image. Never for things your tools cover "
      "(slicing, orders, calls, reminders, music, status). Claude speaks the answer itself.",
      {"task": _s("the whole request, with the context it needs")}, ("task",), speaks=True, acts=True, always=True)
def t_claude(app, task: str):
    brain = app.brain
    if not brain.claude_ok:
        return "Claude isn't available right now (its usage limit).", False
    brain.last_claude_t = time.time()
    spoken, actions = [], []
    from batsy import world

    brain._claude(task, world.block(app, task, limit=1800), lambda s: (spoken.append(s), app._reply(s)),
                  lambda k, a: None, None, actions)  # (it gets what Batsy knows right now, too)
    return " ".join(spoken) or "Claude had nothing to add.", True


# --- seeing, and the Mac ---------------------------------------------------------------------------------------------------
@tool("look", "SEE something: the webcam (what he's holding or showing), the laptop's screen, or his main computer's "
      "screen (source=mac: his Mac or Windows PC, where he usually works). For 'what's on my screen', 'what's this "
      "error', 'what am I holding'. Claude looks and speaks the answer itself.",
      {"source": {"type": "string", "enum": ["webcam", "screen", "mac"]}, "question": _s("what he wants to know")},
      ("source", "question"), tags=r"see|look|screen|holding|this error|what is this|mac|\bpc\b|window|read this",
      speaks=True, always=True)
def t_look(app, source: str, question: str):
    brain = app.brain
    if not getattr(brain, "claude_ok", False) or not hasattr(brain, "_look"):
        return "I can't see right now (Claude isn't available).", False
    spoken, actions = [], []
    brain._look(source if source in ("webcam", "screen", "mac") else "screen", question, "",
                lambda s: (spoken.append(s), app._reply(s)), lambda k, a: None, None, actions)
    return " ".join(spoken) or "I looked but have nothing to say.", bool(spoken)


@tool("mac", "Do something on his MAC or WINDOWS PC (the Batsy desktop apps; device=mac|windows, empty = the one he's "
      "using): notify (a banner there), clipboard (put text on its clipboard: 'copy that to my Mac'; leave text empty "
      "for your last reply), open (a URL or web page there), say (speak there), watch (tell him when some text appears "
      "on its screen: 'tell me when the export finishes' -> text='Export complete'), status (is the app running, what's "
      "he doing on it, time per app today), to_laptop (open what's on it, its page, here on the laptop: 'open this on "
      "the laptop'), from_laptop (the laptop's current browser page, opened there: 'send this page to my Mac').",
      {"action": {"type": "string", "enum": ["notify", "clipboard", "open", "say", "watch", "status", "to_laptop",
                                             "from_laptop"]},
       "text": _s("the text, URL, or words to watch for"),
       "device": {"type": "string", "enum": ["", "mac", "windows"]}}, ("action",),
      tags=r"\bmac\b|macbook|\bpc\b|windows|clipboard|copy (?:that|this|it)|paste|on the laptop|here", acts=True,
      needs=r"(?i)\bmac|macbook|\bpc\b|windows|clipboard|copy|laptop")
def t_mac(app, action: str, text: str = "", device: str = ""):
    from batsy import macapi

    dev = device if device and macapi.online(device) else macapi.pick()
    nm = macapi.name(dev) if dev else ("PC" if device == "windows" else "Mac")
    if action == "status":
        if not dev:
            return "The Batsy app isn't running on the Mac or the PC.", True
        out = []
        for d in macapi.devices():
            today = macapi.activity_today(d)
            out += macapi._lines(d, False)[:1] + ([f"{macapi.name(d)} today: " + ", ".join(
                f"{a} {macapi._dur(s)}" for a, s in today[:5])] if today else [])
        return " ".join(out) or f"The {nm} app is running.", True
    if not dev:
        return f"The Batsy app isn't running on your {nm}, so I can't reach it. Open Batsy there.", False
    text = (text or "").strip()
    if action == "clipboard":
        text = text or getattr(app, "last_said", "") or ""
        if not text:
            return "Nothing to copy.", False
        macapi.send("clipboard", dev, text=text)
        return f"Copied to your {nm}'s clipboard.", True
    if action == "notify":
        macapi.notify("Batsy", text or "Hello from Batsy.", to=dev)
        return f"Sent to your {nm}.", True
    if action == "open":
        if not text:
            return "Open what?", False
        url = text if re.match(r"^[a-z]+://", text) else ("https://" + text if "." in text and " " not in text
                                                          else "https://www.google.com/search?q=" + text.replace(" ", "+"))
        macapi.send("open", dev, url=url)
        return f"Opened {url} on your {nm}.", True
    if action == "say":
        macapi.send("say", dev, text=text or "Hello.")
        return f"Said it on the {nm}.", True
    if action == "watch":
        if not text:
            return "What should I watch for?", False
        return macapi.watch(text, to=dev), True
    if action == "to_laptop":  # handoff: what he's looking at there, here
        c = macapi.ctx(dev)
        if c.get("url"):
            app._open(c["url"])
            return f"Opened {c.get('title') or c['url']} on the laptop.", True
        return (f"There's no web page in front on the {nm} (it's {c.get('app') or 'nothing I can open'}"
                f"{' — ' + c['title'] if c.get('title') else ''}). Send me the file instead.", False)
    if action == "from_laptop":  # handoff the other way: the laptop's browser page, there
        from batsy import browser

        cur = browser.current()
        if not cur:
            return "I don't see a page open in the laptop's browser.", False
        macapi.send("open", dev, url=cur["url"])
        return f"Opened {cur.get('title') or cur['url']} on your {nm}.", True
    return f"Unknown action {action}.", False


from batsy import shop_tools  # noqa: E402,F401  (registers the erp_* tools)
