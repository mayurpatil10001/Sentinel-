"""
Name matching for entity resolution. Pure Python.

normalise() removes punctuation and legal suffixes and unifies common spellings. similarity() is the mean of token-set
Jaccard and character-trigram Jaccard. Names with different legal forms ("RAVI KUMAR" and "RAVI KUMAR (HUF)") never merge
automatically; when the rest of the name is the same they are related instead (an "huf_of" link, for example).
"""
from __future__ import annotations

import re

AUTO_MERGE, REVIEW, FORM_MISMATCH_CAP = 0.92, 0.80, 0.91
_FORMS = [(re.compile(rf"\s(?:{p})$"), form) for p, form in (
    ("LLP|LIMITED LIABILITY PARTNERSHIP|L L P", "llp"),
    ("HUF|H U F|HINDU UNDIVIDED FAMILY", "huf"),
    ("PRIVATE LIMITED|PVT LIMITED|PVT LTD|PRIVATE LTD|P LIMITED|P LTD|PVT|PRIVATE|LIMITED|LTD|CORPORATION|CORP|INCORPORATED|INC|"
     "COMPANY|AND CO|CO", "company"),
    ("TRUSTEES|TRUSTEE|TRUST", "trust"),
    ("MUTUAL FUND|FUND|SCHEME", "fund"))]
_SPELLINGS = {v: k for k, vs in {
    "MOHAMMED": "MOHAMMAD MOHAMED MOHAMAD MUHAMMAD MOHD MD", "SHRI": "SRI SHREE SHRE", "LAKSHMI": "LAXMI LUXMI",
    "AGARWAL": "AGRAWAL AGGARWAL AGGRAWAL", "CHAUDHARY": "CHOUDHARY CHOUDHURY CHOWDHURY CHAUDHURI CHAUDHRY",
    "KUMAR": "KR", "PRAKASH": "PARKASH", "MAHESHWARI": "MAHESWARI MAHESHWARY", "GUPTA": "GUPTHA",
    "TRADING": "TRADERS TRADER"}.items() for v in vs.split()}


def words(name: str) -> str:
    s = re.sub(r"\([^)]*\)", " ", (name or "").upper().replace("&", " AND "))
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", " ", s.replace(".", "" if re.search(r"\b\w\.\w\.", s) else " "))).strip()


def normalise(name: str) -> tuple[str, str]:
    """(name without legal suffixes, legal form); a form in brackets, as in "ANIL AGARWAL (HUF)", counts too."""
    s, form = re.sub(r"^(?:MR|MRS|MS|M S|SMT|DR) (?=\S)", "", words(name)), "none"
    for inner in re.findall(r"\(([^)]*)\)", (name or "").upper()):
        form = next((f for rx, f in _FORMS if rx.search(" " + words(inner))), form)
    for _ in range(3):
        for rx, f in _FORMS:
            short = rx.sub("", s)
            if short != s:
                s, form = short, f if form == "none" else form
                break
        else:
            break
    return " ".join(_SPELLINGS.get(t, t) for t in s.split()), form


def _singular(t: str) -> str:
    if len(t) > 4 and t.endswith("IES"):
        return t[:-3] + "Y"
    return t[:-1] if len(t) > 3 and t.endswith("S") and not t.endswith("SS") else t


def _parts(base: str) -> tuple[list, str]:
    ts = [_singular(t) for t in base.split()]
    return ts, "".join(ts)


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b)


def _trigrams(s: str) -> set:
    s = f"  {s} "
    return {s[i:i + 3] for i in range(len(s) - 2)}


def name_score(a: str, b: str) -> float:
    """Similarity of two names without their legal forms."""
    (ta, ca), (tb, cb) = _parts(a), _parts(b)
    if not ca or not cb:
        return 0.0
    return 1.0 if ca == cb else (_jaccard(set(ta), set(tb)) + _jaccard(_trigrams(ca), _trigrams(cb))) / 2


def similarity(a: tuple[str, str], b: tuple[str, str]) -> float:
    score = name_score(a[0], b[0])
    return score if a[1] == b[1] else min(score, FORM_MISMATCH_CAP)


def relation(form_a: str, form_b: str) -> str:
    """Link type between two same-named entities of different legal forms, e.g. "huf_of" for a person and their HUF."""
    other = {form_a, form_b} - {"none"}
    return f"{other.pop()}_of" if len(other) == 1 else "same_name_as"


def blocks(base: str) -> list[str]:
    """Blocking keys to search (first 4 letters + length bucket, and the neighbouring buckets); [1] is the name's own."""
    s = _parts(base)[1]
    return [f"{s[:4]}|{len(s) // 6 + k}" for k in (-1, 0, 1)]


def replay(events: list[tuple[int, str, dict]]) -> dict[int, int]:
    """(event id, kind, payload) in order → {mention: entity}. An entity's id is the id of its first mention."""
    of, merges = {}, {}
    for eid, kind, p in events:
        if kind == "new_entity":
            of[p["mention"]] = p["mention"]
        elif kind == "auto_merge":
            of[p["mention"]] = p["into"]
            merges[eid] = {"into": p["into"], "other": p["mention"], "mentions": [p["mention"]]}
        elif kind == "merge":
            of.update(dict.fromkeys(p["mentions"], p["into"]))
            merges[eid] = p
        elif kind == "unmerge":
            m = merges.pop(p["event"])
            of.update({x: m["other"] for x in m["mentions"] if of[x] == of[m["into"]]})
    return of
