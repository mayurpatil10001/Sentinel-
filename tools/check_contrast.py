"""
WCAG contrast of the desktop theme's text tokens on bg.card (NIRIKSHAK_UI_REDESIGN.md §2): primary, secondary,
the brand / AI / severity colours ≥ 4.5:1; muted text ≥ 3:1; text.inverse on teal ≥ 4.5:1.

    python -m tools.check_contrast          (exit code 1 when a pair fails)
"""
import sys

from desktop.theme import TOKENS

PAIRS = [  # (foreground, background, minimum)
    ("text.primary", "bg.card", 4.5), ("text.secondary", "bg.card", 4.5), ("text.muted", "bg.card", 3.0),
    ("accent.teal", "bg.card", 4.5), ("ai.gold", "bg.card", 4.5), ("info.blue", "bg.card", 4.5),
    ("sev.critical", "bg.card", 4.5), ("sev.high", "bg.card", 4.5), ("sev.medium", "bg.card", 4.5),
    ("sev.low", "bg.card", 4.5), ("mkt.up", "bg.card", 4.5), ("mkt.down", "bg.card", 4.5),
    ("text.primary", "bg.raised", 4.5), ("text.muted", "bg.raised", 3.0), ("text.inverse", "accent.teal", 4.5),
]


def luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def ratio(fg: str, bg: str) -> float:
    a, b = sorted((luminance(TOKENS[fg]), luminance(TOKENS[bg])), reverse=True)
    return (a + 0.05) / (b + 0.05)


def check() -> list:
    return [(fg, bg, round(ratio(fg, bg), 2), need) for fg, bg, need in PAIRS]


def main() -> int:
    bad = 0
    for fg, bg, r, need in check():
        ok = r >= need
        bad += not ok
        print(f"{'ok ' if ok else 'FAIL'} {fg:16} on {bg:12} {r:5.2f}:1  (needs {need}:1)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
