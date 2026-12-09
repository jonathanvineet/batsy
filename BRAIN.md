# Batsy's brain (the cortex)

One mind that understands, acts and tells the truth about what it did. Written 9 Dec 2026.

## The rule

**Claude is the expert, not the handler.** Batsy's own model (Groq, tools) handles everything routine. Claude is a tool
(`ask_claude`) the brain picks only for something new or hard: writing code, a design, deep research, analysing a document or
image. The old chain in `local_brain._ask` (screensaver, print expert, documents, 3D, code, skills, complex → Claude) now only
runs when Groq is unreachable.

## The flow

```
speech → STT → context_words.correct (names)   → app._local_command (the REFLEXES: ~35 pattern handlers, unchanged)
                                                     │ nothing matched
                                                     ▼
                                                cortex.think(text)
   world.block   facts with ages (printer, company, calls, deadlines, to-dos, mail, presence, open loops)
   focus.block   what "it / the file / the print / him" mean right now
   lexicon       the names he uses (contacts, customers, orders, trackers, things he typed)
   memory        persona.history (last 3 h) + persona.recall (days ago)
        │
        ▼  Groq tool-calling loop (≤ 5 steps)
   cortex_tools: company_*, call_*, slice_model, printer, tracker, reminder, agenda, mail, recall, remember,
                 command (reaches every old reflex), ask_claude (the expert)
        │
        ▼  honesty guard: "I've marked it / logged it / sent it" without a tool that acts and returned ok this turn
           → sent back once, else replaced by "I haven't actually done that"
```

## Modules

| file | job |
|---|---|
| `cortex.py` | the loop, the system prompt, the honesty guard |
| `cortex_tools.py` | typed tools over existing, tested code; each returns a short receipt. `acts=True` tools are what a claim needs |
| `world.py` | the facts block (builds on `context.py`); `open_loops()` = everything promised or pending |
| `focus.py` | the subject of the conversation, derived from what Batsy actually did and heard |
| `context_words.py` | the lexicon: sound-based correction of misheard names toward names he really uses |
| `nudges.py` | proactive: deadlines (7 d, 3 d, 1 d, 6 h), a call it's about to make, orders waiting; one per 40 min, only when he's here |
| `phonecall.commitments` | after a call: what Jonathan must now do → to-do list + reminder |

## Evals

`python tests/brain_eval.py --model openai/gpt-oss-120b` replays real requests (`tests/brain_cases.json`, including every one that
failed) against the cortex with side effects stubbed, and scores tool choice, arguments, the Claude rule and honesty. It pins one
Groq model and paces itself under the free tier (8k tokens/min, 200k/day per model): don't run it while a call is in progress.
Add a case whenever Batsy gets something wrong.

## Adding a capability

Write the function in the module it belongs to, then a `@tool(...)` in `cortex_tools.py` with a plain description, typed
params, `tags` (words that call for it) and `acts=True` if it changes anything. It returns `(receipt, ok)`. Add a case.

## Switching it off

`[brain] cortex = false` in `~/.config/batsy/config.toml` puts the old chain back.

## Where it stands (9 Dec 2026, evening)

Eval history (real requests, side effects stubbed):
- gpt-oss-120b, 33 cases, before any tuning: **28/33**. Failures: said "marked as delivered" with no tool; the call tool wasn't
  offered (keyword tool selection); "Got it" without storing; started music uninvited.
- gpt-oss-20b, 43 cases (10 held-out), after those fixes: **39/43**. Failures: dropped "at 5 pm" (would have rung at once),
  answered a stale to-do instead of the deadline, acted on a question ("when are you calling Rehaan" placed a call).
- qwen3.8-27b (production primary), the 10 earlier failures re-run: **8/10**; the other two were a stale case and a Groq 400.
Fixes that came out of it: every tool always offered; broader claim detection; time/count arguments checked against his words
(`fix_args`); a side-effect tool only runs if his words ask for it (`needs`); information questions never act (`INFO_Q`);
"Claude <name>" -> "call <name>"; a malformed tool call (HTTP 400) no longer rests the model; markdown stripped for speech.

Known limits / next:
- Free tier: ~2.5k tokens a request, so ~70 requests a day per model (3 models). A paid Groq key lifts it.
- The reflexes (old handlers) still run before the cortex; if one misfires, the fix is a case + a tighter pattern, or moving
  that domain behind a tool. Fallback when Groq is down is still the old Claude-first chain.
- Not yet covered by evals: the voice path end to end (STT -> lexicon -> cortex), nudges firing, slice_model live.
- Calls: `[ASK: ...]` tags are parsed without the closing bracket now (a missing one spoke the tag to Rehaan at 5 pm).
