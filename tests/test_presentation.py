"""Presentation mode: names become stable tokens, symbols and everything else stay as they are."""
import re

import pytest

from app.services.presentation_service import Masker

NAMES = ["ABC Investments Pvt. Ltd.", "RAVI KUMAR", "RAVI KUMAR HUF", "Infosys Limited", "TCS Limited", "Prateek"]
TOKEN = re.compile(r"ENT-[0-9a-f]{8}")


@pytest.fixture
def mask():
    return Masker(NAMES, ["INFY", "TCS"], "test-key")


def test_a_name_at_the_end_of_a_text(mask):
    """'RAVI KUMAR HUF' is longer than what is left of the text: this used to crash."""
    assert TOKEN.fullmatch(mask("RAVI KUMAR"))
    assert TOKEN.sub("X", mask("Shares were sold to Ravi Kumar")) == "Shares were sold to X"


def test_one_token_per_name_however_it_is_written(mask):
    assert len({mask(s).rstrip(".") for s in ("ABC Investments Pvt. Ltd.", "ABC INVESTMENTS PRIVATE LIMITED", "abc investments")}) == 1
    assert mask("RAVI KUMAR") != mask("RAVI KUMAR HUF")
    assert Masker(NAMES, [], "other installation")("RAVI KUMAR") != mask("RAVI KUMAR")


def test_symbols_and_plain_text_stay(mask):
    for s in ("TCS and INFY rose 3%", "Coordinated pump, high", "National Stock Exchange of India Limited", ""):
        assert mask(s) == s


def test_names_never_stored_are_caught_by_their_form(mask):
    out = mask("Mr. Somebody New left; Ravi Kumar and Unknown Widgets Private Limited paid Shri A. B. Example")
    for word in ("Somebody", "Kumar", "Widgets", "Example"):
        assert word not in out


def test_nested_results(mask):
    out = mask({"symbol": "INFY", "RAVI KUMAR": [("Prateek", 3)], "url": "https://x/abc-investments-pvt-ltd_1.html"})
    assert out["symbol"] == "INFY" and not re.search("ravi|prateek|abc", str(out), re.I) and "3" in str(out)
