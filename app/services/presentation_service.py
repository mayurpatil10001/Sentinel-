"""
Presentation mode and exports: every person or company name becomes a stable token (ENT-7f3a2b1c); stock symbols stay.

Names come from what the app has stored (disclosures, company names, reviewers). Text is also checked for patterns that
only names have ("… Private Limited", "Mr …"), so a name the app has never stored is replaced too.
shortcut: a person's name in free text, without a title and never disclosed, is not recognised; hide free-text fields if
that matters
"""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict
from functools import lru_cache
from typing import Any, Iterable, Optional

from pydantic import BaseModel

from app.nirikshak_ai.network.names import _parts, normalise

WORD = re.compile(r"[^\W_]+")
SUFFIXES = {"PRIVATE", "PVT", "LIMITED", "LTD", "LLP", "INC", "CORP"}
_CAP = r"(?!ENT-)[A-Z][\w.'&()-]*"
TITLED = re.compile(rf"\b(?:Mr|Mrs|Ms|Shri|Smt|Dr|M/s)\.?\s+{_CAP}(?:\s+{_CAP}){{0,4}}")
LEGAL = re.compile(rf"\b{_CAP}(?:\s+(?:{_CAP}|and|of|&)){{0,7}}?\s+(?:Limited|Ltd|LIMITED|LTD|LLP|L\.L\.P|HUF)\b\.?")
# The exchanges and the regulator are not parties to a case; common words are not names.
KEEP = {"NSE", "BSE", "SEBI", "FYERS", "NIFTY", "SENSEX", "NATIONAL STOCK EXCHANGE OF INDIA", "SECURITIES AND EXCHANGE BOARD OF INDIA"}
COMPANY_DAYS, REFRESH_S = 100, 600
_lock, _cache = threading.Lock(), {}
active = False                    # Presentation mode, set by the desktop
own_names: tuple = ()             # the analyst's own name, from the desktop settings


class Masker:
    def __init__(self, names: Iterable[str], symbols: Iterable[str], key: str):
        self._key = key.encode()
        symbols, self._names, self._lengths = set(symbols), {}, defaultdict(set)
        for name in sorted(set(filter(None, names))):
            words = tuple(WORD.findall(name.upper()))
            short = words
            while short and short[-1] in SUFFIXES:
                short = short[:-1]
            for w in {words, short}:
                if not w or " ".join(w) in KEEP or (len(w) == 1 and (len(w[0]) < 4 or w[0] in symbols or w[0].isdigit())):
                    continue
                self._names.setdefault(w, self.token(name))
                self._lengths[w[0]].add(len(w))
        self.text = lru_cache(20_000)(self._text)

    def token(self, name: str) -> str:
        base, form = normalise(name)
        base = _parts(base)[1] + ("|huf" if form == "huf" else "")
        return f"ENT-{hmac.new(self._key, base.encode(), hashlib.sha256).hexdigest()[:8]}"

    def _text(self, s: str) -> str:
        found = list(WORD.finditer(s))
        upper, out, pos, i = [m.group().upper() for m in found], [], 0, 0
        while i < len(found):
            n = next((n for n in sorted(self._lengths.get(upper[i], ()), reverse=True)
                      if i + n <= len(found) and tuple(upper[i:i + n]) in self._names
                      and (n > 1 or found[i].group()[0].isupper())), 0)
            if n:
                end = i + n
                while end < len(found) and upper[end] in SUFFIXES:
                    end += 1
                out += [s[pos:found[i].start()], self._names[tuple(upper[i:i + n])]]
                pos, i = found[end - 1].end(), end
            else:
                i += 1
        s = "".join(out) + s[pos:]
        for rx in (LEGAL, TITLED):
            s = rx.sub(lambda m: m.group() if normalise(m.group())[0] in KEEP else self.token(m.group()), s)
        return s

    def __call__(self, x: Any) -> Any:
        if isinstance(x, str):
            return self.text(x)
        if isinstance(x, dict):
            return {self(k) if isinstance(k, str) else k: self(v) for k, v in x.items()}
        if isinstance(x, (list, tuple, set)) and not hasattr(x, "_fields"):
            return type(x)(self(v) for v in x)
        if isinstance(x, BaseModel):
            return x.model_copy(update={k: self(v) for k, v in x.__dict__.items()})
        if dataclasses.is_dataclass(x) and not isinstance(x, type):
            return dataclasses.replace(x, **{f.name: self(getattr(x, f.name)) for f in dataclasses.fields(x) if f.init})
        return x


def _token_key(platform) -> str:
    """Per-installation secret, so nobody can turn tokens back into names with a list of public names."""
    ms = platform.model_store
    if not ms.versions("name_token_key"):
        ms.save("name_token_key", {"key": secrets.token_hex(32)})
    return ms.load("name_token_key", 1)["key"]


def _column(ms, dataset: str, column: str, days: Optional[int] = None) -> set:
    out = set()
    for d in ms.dates(dataset)[-days if days else None:]:
        out.update(ms.read(dataset, d, d, columns=[column])[column].dropna())
    return out


def masker(db) -> Masker:
    """Built in a worker thread; reused for ten minutes or until forget()."""
    from app.db.models import EntityMention, Instrument, Verdict
    from app.platform.profile import get_platform
    from app.services.network_service import NAME_COLUMNS
    from app.services.sebi_order_service import hidden_names
    key = (str(db.get_bind().url), own_names)
    with _lock:
        if _cache and time.monotonic() - _cache["at"] < REFRESH_S and _cache["key"] == key:
            return _cache["masker"]
        platform = get_platform()
        ms, names, symbols = platform.market_store, set(own_names), set()
        names |= {n for (n,) in db.query(EntityMention.raw_name)} | {n for (n,) in db.query(Verdict.reviewer).distinct()}
        symbols |= {s for (s,) in db.query(Instrument.symbol)}
        names |= hidden_names(db)
        for dataset, column in NAME_COLUMNS.items():
            names |= _column(ms, dataset, column)
        for dataset in ("bulk_deals", "block_deals"):
            names |= _column(ms, dataset, "security_name")
        names |= _column(ms, "announcements", "company", COMPANY_DAYS)
        symbols |= _column(ms, "cm_bhavcopy", "symbol", 1)
        _cache.update(at=time.monotonic(), key=key, masker=Masker(names, symbols, _token_key(platform)))
        return _cache["masker"]


def forget() -> None:
    """Build the list of names again next time (the data changed)."""
    with _lock:
        _cache.clear()


def record_reveal(db, what: str, who: str, rows: int) -> None:
    """Real names left the app in an export: written to the audit log before the export is made."""
    from app.security.access_log import log_evidence_access
    log_evidence_access(db, f"names:{what}"[:36], who or "desktop analyst", True, rows)
