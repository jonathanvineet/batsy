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


def ready() -> bool:
    return bool(os.environ.get("GROQ_API_KEY")) and time.time() > _down_until and bool(_up())


def _up(prefer: str | None = None) -> list[str]:
    order = ([prefer] if prefer else []) + [m for m in MODELS if m != prefer]
    return [m for m in order if time.time() > _down.get(m, 0)]


def _rest(model: str, e: Exception) -> None:
    """A model failed: rested for the rest of the minute if it's the rate limit, else a while; all out = offline."""
    global _down_until
    _down[model] = time.time() + (30 if "429" in str(e) else 120)
    if not _up():
        _down_until = time.time() + 30
    log.warning("groq %s: %s", model, e)


def stream(messages: list[dict], max_tokens: int = 200, model: str | None = None, effort: str = "low"):
    """The answer's text as it arrives, from the first model with tokens left (raises if none could answer)."""
    last = None
    for m in _up(model):
        said = False
        try:
            for piece in _stream_one(messages, max_tokens, m, effort):
                said = True
                yield piece
            return
        except Exception as e:
            _rest(m, e)
            last = e
            if said:  # half an answer already spoken: no second voice starting over
                raise
    raise last or RuntimeError("no Groq model available")


def _stream_one(messages: list[dict], max_tokens: int, model: str, effort: str = "low"):
    body = {"model": model, "messages": messages, "stream": True, "temperature": 0.4, "max_completion_tokens": max_tokens}
    if model.startswith("openai/gpt-oss"):
        body["reasoning_effort"] = effort  # it thinks first (hidden): a little ("low"), so the first word stays quick
    req = urllib.request.Request(URL, json.dumps(body).encode(), {
        "Authorization": f"Bearer {os.environ['GROQ_API_KEY']}", "Content-Type": "application/json",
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


def chat(messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 600, prefer: str | None = None) -> tuple[str, list[dict]]:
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
    for model in _up(prefer):
        body = {"model": model, "messages": out, "temperature": 0.3, "max_completion_tokens": max_tokens}
        if model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = "low"
        if tools:
            body["tools"] = tools
        req = urllib.request.Request(URL, json.dumps(body).encode(), {
            "Authorization": f"Bearer {os.environ['GROQ_API_KEY']}", "Content-Type": "application/json",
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
            _rest(model, e)
            last = e
        except Exception as e:
            _rest(model, e)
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
