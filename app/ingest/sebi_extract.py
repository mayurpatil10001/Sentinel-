"""
Rule-based extraction from the text of a SEBI order. Everything it finds is a proposal: a person confirms or corrects it
in the SEBI Import screen before it is used. Stdlib only.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime
from typing import Optional

MIN_TEXT = 500                          # less than this is a scanned PDF without text
# What the order is about → (words that show it, alert patterns it can confirm)
KINDS = {
    "circular trading": (r"synchroni[sz]ed trad|circular trad|reversal trade|wash trad|self.?trad|structured trad",
                         ("circular_trading", "bulk_deal_roundtrip")),
    "pump and dump": (r"pump.{0,5}dump|bulk sms|telegram|stock tips|manipulat\w+ (?:of |in )?(?:the )?price|"
                      r"LTP contribution|contribut\w+ to (?:the )?(?:positive )?LTP|artificial(?:ly)? (?:increas|inflat|rais|ris)\w* (?:in |of )?(?:the )?(?:price|volume|demand)|offload",
                      ("coordinated_pump", "pump_lifecycle", "circuit_streak", "thin_volume_pump", "momentum_reversal")),
    "spoofing": (r"spoof\w*|layering of orders|order layering", ("spoofing_layering",)),
    "cross-segment or expiry-day": (r"cross.?segment|expiry day|on \w+ expiry|closing auction|marking the close",
                                    ("option_pinning", "basis_distortion")),
    "insider trading": (r"\bUPSI\b|insider trading in the scrip|unpublished price sensitive", ("pre_announcement",)),
    "front running": (r"front.?running", ()),
}
TITLE_WEIGHT, MIN_HITS = 1000, 3
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
DAY = rf"(?:{MONTH}\.? \d{{1,2}}(?:st|nd|rd|th)?,? \d{{4}}|\d{{1,2}}(?:st|nd|rd|th)? {MONTH}\.?,? \d{{4}}|\d{{1,2}}[./-]\d{{1,2}}[./-]\d{{4}})"
RANGE = re.compile(rf"({DAY}) (?:to|till|until|and|-|–) ({DAY})", re.I)
YEARS = re.compile(r"FY ?(\d{4})(?:-\d{2,4})? to FY ?(\d{4})", re.I)
PERIOD = re.compile(r"(?:investigation|examination|inspection) period|\bIP\b", re.I)
REF = re.compile(r"\b(?:WTM|QJA|Order|AO)/[A-Z][\w.&/ -]*?\d{4}-\d{2}(?:/ ?\d+(?:-\d+)?)?")
ROW = re.compile(r"^(?:noticee )?(?:no\. ?)?\d{1,3}[.)]?\s+(?:\d{1,3}[.)]?\s+)?(\S.*)$", re.I)
FURNITURE = re.compile(r"Page \d+ of \d+|^(?:noticee|sr\.?|sl\.?|no\.?|names? of|pan|permanent|number|\W*$)", re.I)
NOTICEES_END = re.compile(r"\(?(?:the )?(?:above|aforesaid|entities)|\(the|in the matter|table of contents|(?:[A-Z]\. ?)?(?:brief )?background", re.I)
NOT_NAMES = {"order", "background", "category", "limited", "ltd", "member", "management", "noticee", "nse", "bse", "pan", "segment", "firm",
             "consultants", "securities", "private limited", "company"}
CAP = r"(?:[A-Z][\w.&()-]*|and|of|&)"
COMPANY = re.compile(rf"(?i:in the (?:matter|scrip) of )(?:.*?\b(?:of|in|by) (?:the )?)??((?!IPO\b)[A-Z][\w.&()-]*(?: {CAP})*? (?:Limited|LIMITED|Ltd))\b")
GUILTY = re.compile(r"hereby impose|penalty is (?:being |hereby )?imposed|impose the following penalt|restrained from accessing|"
                    r"shall disgorge|debarred from", re.I)
CLEARED = re.compile(r"disposed of,? without (?:the )?imposition|alleged against the noticees?.{0,40} not established", re.I)


def _day(s: str) -> Optional[date]:
    s = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", s, flags=re.I)
    if re.search("[A-Za-z]", s):
        words = re.findall(r"[A-Za-z]+|\d+", s)
        month = next(w for w in words if w.isalpha())
        s = " ".join([month[:3], *(w for w in words if w != month)])
        fmt = "%b %d %Y"
    else:
        s, fmt = re.sub(r"[./]", "-", s), "%d-%m-%Y"
    try:
        return datetime.strptime(s, fmt).date()
    except ValueError:
        return None


def _period(flat: str) -> tuple[Optional[date], Optional[date]]:
    """The date range the order calls its investigation period; else the first range right after the word "period"."""
    best = None
    for m in RANGE.finditer(flat):
        a, b, before = _day(m[1]), _day(m[2]), flat[max(0, m.start() - 60):m.start()]
        if a and b and a < b:
            if PERIOD.search(flat[m.end():m.end() + 90]) or PERIOD.search(before):
                return a, b
            if best is None and "period" in before.lower():
                best = a, b
    if best is None and (m := YEARS.search(flat)):
        best = date(int(m[1]) - 1, 4, 1), date(int(m[2]), 3, 31)
    return best or (None, None)


def clean_names(names) -> list[str]:
    """Without duplicates, registration numbers and leftover table words."""
    found = (" ".join(re.sub(r"^\s*\d{1,3}[.)]?\s*(?=[A-Z*(])|\S*\d{4,}\S*", "", n).split()).strip(" .,*:") for n in names)
    return list(dict.fromkeys(n for n in found if re.search(r"[A-Za-z]{3}", n) and n.lower() not in NOT_NAMES))


def _is_name(s: str) -> bool:
    words = [w for w in s.split("(formerly")[0].split() if w.lower() not in ("and", "of", "the")]
    return sum(not w.strip("(\"'").islower() for w in words) > 0.7 * len(words)


def _noticees(text: str) -> list[str]:
    start = re.search(r"in respect of", text, re.I)
    out: list[str] = []
    header = False
    for line in text[start.end():].splitlines() if start else ():
        line = " ".join(line.split())
        if out and NOTICEES_END.match(line):
            break
        m = ROW.match(line)
        if m and not _is_name(m[1]):
            break                                                   # the order's first numbered paragraph
        if not m and not out and header and not FURNITURE.search(line) and _is_name(line) and re.match("[A-Z]", line):
            out.append(line)                                        # a single noticee has no number
            continue
        header = header or bool(re.search(r"\bPAN\b", line))
        if m and not FURNITURE.search(line.split(" ", 1)[1]):
            out.append(m[1])
        elif out and not m and not FURNITURE.search(line) and len(line) < 40 and re.match(r"[A-Z(]", line):
            out[-1] += " " + line                                   # a name that wrapped to the next line
        if len(out) >= 300:
            break
    return clean_names(out)


def company_only(s: str) -> str:
    return re.sub(r"^(?:financial statements|affairs|IPO|GDR issue|GDRs?|enquiry proceedings) (?:of|by|against) (?:M/s\.? )?", "", s, flags=re.I)


def _company(title: str, flat: str) -> str:
    """The company the order is about, as written."""
    if m := COMPANY.search(" ".join(title.split())):
        return company_only(m[1])
    names = Counter(re.findall(rf"scrip of (?:M/s\.? )?([A-Z][\w.&-]*(?: {CAP}){{0,5}} (?:Limited|Ltd))\b", flat))
    return names.most_common(1)[0][0] if names else ""


def _outcome(title: str, flat: str) -> tuple[str, str]:
    """(interim | final, confirmed | dismissed | "" when a person must decide)"""
    if re.search(r"revocation|corrigendum|exemption|settlement|confirmatory", title, re.I):
        return "final", ""                                          # says nothing new about what happened
    if re.search(r"interim", title, re.I):
        return "interim", "confirmed"
    end = flat[int(len(flat) * 0.6):]
    guilty, cleared = bool(GUILTY.search(end)), bool(CLEARED.search(end))
    return "final", "" if guilty == cleared else "confirmed" if guilty else "dismissed"


def kind_of(title: str, flat: str) -> str:
    hits = {k: len(re.findall(rx, flat, re.I)) + TITLE_WEIGHT * len(re.findall(rx, title, re.I)) for k, (rx, _p) in KINDS.items()}
    best = max(hits, key=hits.get)
    return best if hits[best] >= MIN_HITS else ""


def extract(text: str, title: str) -> dict:
    flat = " ".join(text.split())
    start, end = _period(flat)
    order_type, outcome = _outcome(title, flat)
    ref = REF.search(flat)
    return {"order_ref": ref[0].replace("/ ", "/") if ref else "", "order_type": order_type, "outcome": outcome,
            "company": _company(title, flat), "period_start": start.isoformat() if start else "",
            "period_end": end.isoformat() if end else "", "kind": kind_of(title, flat), "noticees": _noticees(text)}
