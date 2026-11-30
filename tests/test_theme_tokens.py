"""NIRIKSHAK_UI_REDESIGN.md §9: colour tokens are the single source of colour; contrast passes."""
import re
from pathlib import Path

from desktop.theme import SERIES, TOKENS

DESKTOP = Path(__file__).resolve().parent.parent / "desktop"
HEX = re.compile(r"#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")


def _sources():
    for p in sorted(DESKTOP.rglob("*")):
        if p.suffix in (".py", ".qss") and "__pycache__" not in p.parts:
            yield p, p.read_text(encoding="utf-8")


def test_no_hex_colour_outside_theme():
    offenders = [f"{p.relative_to(DESKTOP)}: {m}" for p, s in _sources() if p.name != "theme.py"
                 for m in HEX.findall(s)]
    assert offenders == [], offenders


def test_every_token_is_used():
    used = ""
    for p, s in _sources():
        used += s[s.index("def css("):] if p.name == "theme.py" else s      # skip the TOKENS definition itself
    dead = []
    for k in TOKENS:
        direct = re.search(r"['\"]%s['\"]" % re.escape(k), used)
        via_palette = k in SERIES and "theme.series(" in used      # chart series are consumed in palette order
        if not (direct or via_palette):
            dead.append(k)
    assert dead == [], dead


def test_contrast_passes():
    from tools.check_contrast import check
    failing = [(fg, bg, r, need) for fg, bg, r, need in check() if r < need]
    assert failing == [], failing
