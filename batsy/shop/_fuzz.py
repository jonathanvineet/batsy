"""token_set_ratio without a hard dependency: rapidfuzz when it's installed (Batsy's venv has it), difflib otherwise."""
try:
    from rapidfuzz.fuzz import token_set_ratio  # noqa: F401
except ImportError:  # pragma: no cover - only where rapidfuzz isn't installed
    from difflib import SequenceMatcher

    def token_set_ratio(a: str, b: str) -> float:
        ta, tb = set(a.lower().split()), set(b.lower().split())
        if not ta or not tb:
            return 0.0
        common = ta & tb
        if common and (common == ta or common == tb):
            return 100.0
        s = " ".join(sorted(common))
        x, y = (s + " " + " ".join(sorted(ta - tb))).strip(), (s + " " + " ".join(sorted(tb - ta))).strip()
        return 100 * max(SequenceMatcher(None, s, x).ratio() if s else 0, SequenceMatcher(None, s, y).ratio() if s else 0,
                         SequenceMatcher(None, x, y).ratio())
