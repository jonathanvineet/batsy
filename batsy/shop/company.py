"""What DreamForge is and does (shop/company.md, which you edit): the one description Batsy uses everywhere."""
from batsy.config import DATA_DIR

FILE = DATA_DIR / "shop" / "company.md"


def profile(limit: int = 6000) -> str:
    try:
        return FILE.read_text()[:limit]
    except OSError:
        return ""


def short() -> str:
    """The first paragraph and the service list: enough for a prompt that is not about the company itself."""
    t = profile()
    return t.split("## Software service")[0].strip()[:1800]
