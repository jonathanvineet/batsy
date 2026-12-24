"""Groq (free tier): Qwen 3.8 27B for everyday talk, under a second to the first word. Far smarter than the HP's
3B model, which stays the fallback. Needs GROQ_API_KEY in ~/.config/batsy/env (free at console.groq.com/keys).

  stream(messages)   the answer's text as it arrives (raises on any failure, so the caller falls back)
"""
import json
import logging
import os
import time
import urllib.error
import urllib.request

log = logging.getLogger("batsy.groq")
URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "qwen/qwen3.8-27b"  # follows a conversation best (gpt-oss-120b kept repeating its last answer)
# the free tier allows 8,000 tokens a minute per model (and Batsy's prompts are ~3,000): at a model's limit, the next
MODELS = [MODEL, "openai/gpt-oss-120b", "openai/gpt-oss-20b"]
_down: dict[str, float] = {}  # model -> until when it's resting (its minute's tokens used up, or failing)
_down_until = 0.0  # every model failing (offline): the HP for a while


def _keys() -> list[str]:
    """Every Groq key: GROQ_API_KEY, plus any in GROQ_API_KEYS (comma-separated). Each key has its own rate limit, so
    when one is at its limit the next one answers."""
    out = []
    for k in [os.environ.get("GROQ_API_KEY", "")] + os.environ.get("GROQ_API_KEYS", "").split(","):
        k = k.strip()
        if k and k not in out:
            out.append(k)
    return out


def ready() -> bool:
    return bool(_keys()) and time.time() > _down_until and bool(_up())


def _combos(prefer: str | None = None) -> list[tuple[str, int]]:
    """(model, key number) pairs that aren't resting, best model first, every key tried before a lesser model."""
    order = ([prefer] if prefer else []) + [m for m in MODELS if m != prefer]
    n = len(_keys())
    return [(m, i) for m in order for i in range(n) if time.time() > _down.get(f"{m}#{i}", 0)]


def _up(prefer: str | None = None) -> list[str]:
    seen: list[str] = []
    for m, _ in _combos(prefer):
        if m not in seen:
            seen.append(m)
    return seen


def _rest(model: str, e: Exception, ki: int = 0) -> None:
    """A model failed on one key: rested for the rest of the minute if it's the rate limit, else a while; all out = offline."""
    global _down_until
    if "413" in str(e):  # the request itself is too big: not an outage, nothing rests (chat() sends it again, smaller)
        log.warning("groq %s (key %d): %s", model, ki + 1, e)
        return
    _down[f"{model}#{ki}"] = time.time() + (30 if "429" in str(e) else 120)
    if not _up():
        _down_until = time.time() + 30
    log.warning("groq %s (key %d): %s", model, ki + 1, e)


def stream(messages: list[dict], max_tokens: int = 200, model: str | None = None, effort: str = "low"):
    """The answer's text as it arrives, from the first model with tokens left (raises if none could answer)."""
    last = None
    for m, ki in _combos(model):
        said = False
        try:
            for piece in _stream_one(messages, max_tokens, m, effort, _keys()[ki]):
                said = True
                yield piece
            return
        except Exception as e:
            _rest(m, e, ki)
            last = e
            if said:  # half an answer already spoken: no second voice starting over
                raise
    raise last or RuntimeError("no Groq model available")


def _stream_one(messages: list[dict], max_tokens: int, model: str, effort: str = "low", key: str = ""):
    body = {"model": model, "messages": messages, "stream": True, "temperature": 0.4, "max_completion_tokens": max_tokens}
    if model.startswith("openai/gpt-oss"):
        body["reasoning_effort"] = effort  # it thinks first (hidden): a little ("low"), so the first word stays quick
    req = urllib.request.Request(URL, json.dumps(body).encode(), {
        "Authorization": f"Bearer {key or _keys()[0]}", "Content-Type": "application/json",
        "User-Agent": "batsy"})
    with urllib.request.urlopen(req, timeout=15) as r:
        for line in r:
            line = line.decode().strip()
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            ch = json.loads(line[6:]).get("choices") or [{}]  # (the last chunk can be only usage numbers)
            piece = ch[0].get("delta", {}).get("content")
            if piece:
                yield piece


def _chat_once(messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 600, prefer: str | None = None) -> tuple[str, list[dict]]:
    """One answer that may call Batsy's tools. Takes and returns Ollama-style messages and calls (the local
    model's loop runs unchanged): (text, [{"function": {"name", "arguments": {...}}}])."""
    out, ids = [], []
    for i, m in enumerate(messages):  # OpenAI's format pairs each tool result with its call's id
        if m["role"] == "assistant" and m.get("tool_calls"):
            calls = []
            for j, c in enumerate(m["tool_calls"]):
                ids.append(f"c{i}_{j}")
                fn = c.get("function", {})
                args = fn.get("arguments")
                calls.append({"id": ids[-1], "type": "function", "function": {
                    "name": fn.get("name", ""), "arguments": args if isinstance(args, str) else json.dumps(args or {})}})
            out.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": ids.pop(0) if ids else "c0", "content": m.get("content", "")})
        else:
            out.append({"role": m["role"], "content": m.get("content", "")})
    msg, last = None, None
    for model, ki in _combos(prefer):
        body = {"model": model, "messages": out, "temperature": 0.3, "max_completion_tokens": max_tokens}
        if model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = "low"
        if tools:
            body["tools"] = tools
        req = urllib.request.Request(URL, json.dumps(body).encode(), {
            "Authorization": f"Bearer {_keys()[ki]}", "Content-Type": "application/json",
            "User-Agent": "batsy"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                msg = json.loads(r.read())["choices"][0]["message"]
            break
        except urllib.error.HTTPError as e:
            if e.code == 400:  # the model wrote a malformed tool call: its slip, not an outage. Next model for this
                last = e       # one (one 400 used to rest the primary model for two minutes: everything after it failed)
                try:
                    body_txt = e.read().decode(errors="replace")[:260]
                except Exception:
                    body_txt = ""
                log.info("groq %s: 400, trying the next model: %s", model, body_txt)
                continue
            _rest(model, e, ki)
            last = e
        except Exception as e:
            _rest(model, e, ki)
            last = e
    if msg is None:
        raise last or RuntimeError("no Groq model available")
    calls = []
    for c in msg.get("tool_calls") or []:
        try:
            args = json.loads(c["function"].get("arguments") or "{}")
        except ValueError:
            args = {}
        args = {k: v for k, v in args.items() if k} if isinstance(args, dict) else {}  # (it sends {"": {}} for none)
        calls.append({"function": {"name": c["function"]["name"], "arguments": args}})
    return (msg.get("content") or "").strip(), calls


def _compact(messages: list[dict], system_chars: int, other_chars: int, keep: int) -> list[dict]:
    """The same conversation, smaller: the system prompt and every long message cut, only the last `keep` turns."""
    sys_ = [m for m in messages if m["role"] == "system"][:1]
    rest = [m for m in messages if m["role"] != "system"][-keep:]
    while rest and rest[0]["role"] == "tool":   # (a tool result without its call is invalid)
        rest = rest[1:]
    out = []
    for m in sys_ + rest:
        c = m.get("content") or ""
        lim = system_chars if m["role"] == "system" else other_chars
        if len(c) > lim:   # keep the start and the end: the rules come first, the question comes last
            c = c[:lim * 2 // 3] + "\n[...]\n" + c[-lim // 3:]
        out.append({**m, "content": c})
    return out


def chat(messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 600, prefer: str | None = None) -> tuple[str, list[dict]]:
    """Groq's free tier answers 413 "payload too large" when a request is over its tokens-per-minute budget (every model, every
    key, at once). That used to end the turn with a generic reply. Now the same request is tried again, smaller each time:
    long messages cut, then older turns dropped, then only the tools' names."""
    try:
        return _chat_once(messages, tools, max_tokens, prefer)
    except urllib.error.HTTPError as e:
        if e.code != 413:
            raise
        err = e
    for system_chars, other_chars, keep, slim in ((9000, 3000, 8, False), (5000, 1500, 4, True), (2500, 800, 2, True)):
        small = _compact(messages, system_chars, other_chars, keep)
        t = [{**x, "function": {**x["function"], "description": (x["function"].get("description") or "")[:140]}} for x in tools] \
            if (tools and slim) else tools
        try:
            log.info("groq: request too large, retrying smaller (%d chars)", sum(len(m.get("content") or "") for m in small))
            return _chat_once(small, t, max_tokens, prefer)
        except urllib.error.HTTPError as e2:
            if e2.code != 413:
                raise
            err = e2
    raise err
