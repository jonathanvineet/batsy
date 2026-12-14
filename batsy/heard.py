"""Mishearings of Batsy's own commands, fixed by the shape of the sentence (not by names: context_words.py does those).

"Music had thirty buttons" is "music at thirty percent": after a number, "buttons / persons / percentage / per cent" is "percent",
and "had / add / and / that" right after "music" or "volume" is "at". Only fires on a number next to a known command word,
so ordinary sentences are left alone.
"""
import re

NUM = r"(?:\d{1,3}|zero|ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|a hundred|one hundred|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[- ](?:one|two|three|four|five|six|seven|eight|nine)|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|five|fifteen)"
PERCENT = r"(?:per ?cent(?:age)?|percentage|buttons?|bottoms?|persons?|parents?|presents?|per cents?|percentile|bitcoins?)"
RULES = [
    (re.compile(rf"(?i)\b(music|volume|sound|speaker)\s+(?:had|add|and|that|app|at the|a)\s+({NUM})\b"), r"\1 at \2"),
    (re.compile(rf"(?i)\b(music|volume|sound|speaker)\s+(?:to|at)?\s*({NUM})\s+{PERCENT}\b"), r"\1 at \2 percent"),
    (re.compile(rf"(?i)\b(volume|music|sound)\s+({NUM})\s*$"), r"\1 at \2 percent"),
    (re.compile(rf"(?i)\b({NUM})\s+{PERCENT}\b(?=.{{0,12}}$)"), r"\1 percent"),
]


def fix(text: str) -> str:
    if not text:
        return text
    out = text
    for rx, rep in RULES[:2]:
        out = rx.sub(rep, out)
    if re.search(r"(?i)\b(music|volume|sound|speaker)\b", out):
        for rx, rep in RULES[2:]:
            out = rx.sub(rep, out)
    return out
