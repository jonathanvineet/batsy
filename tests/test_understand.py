"""Real mishearings from the microphone (2026-12-21) and what Batsy must make of them. Needs the shop's customers
(Henrita, Megha) in the local database, so it is skipped on a machine without them."""
import pytest

from batsy import context_words, understand

HAVE = {"henrita", "megha"} <= understand._customers()
pytestmark = pytest.mark.skipif(not HAVE, reason="the customers are not in this machine's shop")

CASES = [
    ("Court Henrietta for three hundred.", "Quote Henrita for three hundred."),
    ("Fort Henrietta for three hundred.", "Quote Henrita for three hundred."),
    ("Pop and Henrietta's order.", "Slice Henrita order."),
    ("Sen Henrietta is an invoice in the group.", "Send Henrita is an invoice in the group."),
    ("Send Henry's revoice to Henryta.", "Send Henry's invoice to Henrita."),
]
UNTOUCHED = ["What is the weather today", "Play Fort Minor", "Open Henrita order", "Quote Henrita for 300",
             "Open Batman for GoFundMe."]


@pytest.mark.parametrize("heard,want", CASES)
def test_misheard(heard, want):
    assert context_words.correct(heard) == want


@pytest.mark.parametrize("text", UNTOUCHED)
def test_left_alone(text):
    assert context_words.correct(text) == text
