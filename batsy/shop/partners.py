"""The partner split: who shares a job's making cost and who shares its profit (set in PrintDesk Pro, kept here).

Default (Jonathan, 17 Dec 2026): the making cost is split in 2 between DreamForge and Eucreate3D; the profit in 4 between
Jonathan, Rehaan, Karan and Eucreate3D. Both lists are equal shares.
"""
import json

from batsy.config import DATA_DIR

FILE = DATA_DIR / "shop" / "partners.json"
DEFAULT = {"cost": ["DreamForge", "Eucreate3D"], "profit": ["Jonathan", "Rehaan", "Karan", "Eucreate3D"]}


def get(with_partner: bool = True) -> dict:
    """The shares. with_partner False = a job DreamForge printed itself: Eucreate3D is only part of jobs printed with them."""
    try:
        d = json.loads(FILE.read_text())
        out = {"cost": list(d.get("cost") or DEFAULT["cost"]), "profit": list(d.get("profit") or DEFAULT["profit"])}
    except (OSError, ValueError):
        out = {k: list(v) for k, v in DEFAULT.items()}
    if not with_partner:
        out = {k: [x for x in v if x.lower() != "eucreate3d"] or (["DreamForge"] if k == "cost" else ["Jonathan"]) for k, v in out.items()}
    return out


def save(cost: list, profit: list) -> dict:
    clean = lambda xs: [str(x).strip()[:40] for x in xs if str(x).strip()][:10]  # noqa: E731
    d = {"cost": clean(cost) or DEFAULT["cost"], "profit": clean(profit) or DEFAULT["profit"]}
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(d, indent=1))
    return d
