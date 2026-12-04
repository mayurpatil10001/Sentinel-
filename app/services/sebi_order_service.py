"""
Published SEBI orders: list them, read them, propose what they say, and use only what a person has confirmed.

A confirmed order gives verdicts to matching alerts (the same import as the CSV), links its noticees in the network, and
becomes a case in the fingerprint library. SEBI's site is asked politely; when it refuses, nothing is worked around.
Its lists only show the latest 25 orders; older ones come from SEBI's yearly summaries, or are added by link.
"""
from __future__ import annotations

import csv
import io
import logging
import re
import zipfile
from datetime import date, datetime, timedelta
from html import unescape
from typing import Optional
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree

from sqlalchemy.orm import Session

from app.db.models import SebiOrder, SebiOrderReview
from app.ingest.disclosures import without_pan
from app.ingest.sebi_extract import KINDS, MIN_TEXT, company_only, extract, kind_of
from app.nirikshak_ai.network.names import normalise
from app.services import network_service, presentation_service, verdict_service

logger = logging.getLogger(__name__)
SITE = "https://www.sebi.gov.in/"
LISTS = [f"{SITE}sebiweb/home/HomeAction.do?doListing=yes&sid=2&ssid=9&smid={n}" for n in (2, 6)]   # Members, Adjudicating Officers
YEARLY = [f"{SITE}enforcement/orders/{f}" for f in ("Order-11B-2020_new.xlsx", "Order-11B-2021.xlsx", "Order-11B-2022.xlsx",
                                                    "11B%20Order%20Summar%2001.01.2022%20to%2031.08.2022.xlsx")]
COMPANIES = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
FIRST_DAY, PER_DAY, MAX_PAGES = date(2020, 1, 1), 10, 250
OPEN = ("new", "proposed", "needs_manual")
ROW = re.compile(r'<td>([A-Z][a-z]{2} \d{2}, \d{4})</td>\s*<td><a href="(https://www\.sebi\.gov\.in/enforcement/orders/[^"]+)"[^>]*title="([^"]*)"')
NOT_A_CASE = re.compile(r"exemption|corrigendum|revocation|confirmatory|settlement", re.I)
XL = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


# ── reading SEBI's site ──────────────────────────────────────────────────────
def parse_listing(html: str) -> list[dict]:
    rows = [{"order_date": datetime.strptime(d, "%b %d, %Y").date(), "url": u,
             "title": " ".join(unescape(t).split("<br>")[0].split())} for d, u, t in ROW.findall(html)]
    if not rows:
        raise ValueError("SEBI orders list: no orders found (has the page changed?)")
    return rows


def parse_yearly(raw: bytes, url: str) -> list[dict]:
    """SEBI's yearly summary of 11B orders: no investigation period, so a person has to add it."""
    book, out = zipfile.ZipFile(io.BytesIO(raw)), []
    strings = [without_pan("".join(t.text or "" for t in si.iter(f"{XL}t")))
               for si in ElementTree.fromstring(book.read("xl/sharedStrings.xml"))] if "xl/sharedStrings.xml" in book.namelist() else []
    for row in ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml")).iter(f"{XL}row"):
        c = {re.sub(r"\d", "", x.get("r")): (strings[int(v)] if x.get("t") == "s" else v) for x in row if (v := x.findtext(f"{XL}v"))}
        ref, day, company = (" ".join(c.get(k, "").split()) for k in "ABC")
        kind = " ".join(c.get("F", "").split())
        if not re.fullmatch(r"\d{5}(\.\d+)?", day) or NOT_A_CASE.search(kind) or not re.search(r"\b(?:Limited|Ltd)\b", company, re.I):
            continue
        text = " ".join(c.get("E", "").split())
        names = [re.sub(r"\b\d{6,}\b|^[\d.\s]+", "", n).strip(" .,") for n in re.split(r"\n|,|;|\s\d{1,3}\.\s", c.get("D", ""))]
        interim = bool(re.search("interim", kind, re.I))
        out.append({"url": f"{url}#{ref}", "title": f"{kind} in the matter of {company}", "order_date": date(1899, 12, 30) + timedelta(int(float(day))),
                    "fields": {"order_ref": ref, "order_type": "interim" if interim else "final", "outcome": "", "company": company_only(company),
                               "period_start": "", "period_end": "", "kind": kind_of(company, text),
                               "noticees": list(dict.fromkeys(n for n in names if re.search("[A-Za-z]{3}", n)))}})
    return out


def _add(db: Session, rows: list[dict]) -> int:
    known = {u for (u,) in db.query(SebiOrder.url)}
    new = {r["url"]: r for r in rows if r["url"] not in known and r["order_date"] >= FIRST_DAY}
    for r in new.values():
        db.add(SebiOrder(url=r["url"], title=r["title"][:1024], order_date=r["order_date"], fields=r.get("fields") or {},
                         status="needs_manual" if r.get("fields") else "new"))
    db.commit()
    return len(new)


def pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader
    return without_pan("\n".join(p.extract_text() or "" for p in list(PdfReader(io.BytesIO(raw)).pages)[:MAX_PAGES]))


def _companies(fetcher) -> dict[str, str]:
    """{company name: NSE symbol} from NSE's list of listed companies; empty when it can't be read (a person fills it in)."""
    try:
        text = (fetcher.fetch_url(COMPANIES, "NSE company list") or b"").decode("utf-8", "replace")
    except Exception as e:
        logger.warning("NSE company list not read: %s", e)
        return {}
    return {normalise(r["NAME OF COMPANY"])[0]: r["SYMBOL"] for r in csv.DictReader(io.StringIO(text)) if r.get("NAME OF COMPANY")}


def _read(companies: dict, order: SebiOrder, fetcher) -> None:
    page = fetcher.fetch_url(order.url, "SEBI order") or b""
    m = re.search(r"file=(https?://[^'\"&]+\.pdf)", page.decode("utf-8", "replace"), re.I)
    link = _sebi_url(urljoin(order.url, m[1])) if m else ""
    _propose(companies, order, pdf_text(fetcher.fetch_url(link, "SEBI order PDF") or b"") if link else "")


def _propose(companies: dict, order: SebiOrder, text: str) -> None:
    fields = extract(text, order.title)
    order.fields = {**fields, "symbol": companies.get(normalise(fields["company"])[0], "") if fields["company"] else ""}
    order.status = "proposed" if len(text) >= MIN_TEXT else "needs_manual"


def refresh(db: Session, fetcher=None, limit: int = PER_DAY) -> dict:
    """List new orders and read up to `limit` of them, newest first. SourceRefused is the caller's to show."""
    from app.ingest.fetch import NSEFetcher, SourceRefused
    fetcher = fetcher or NSEFetcher()
    added = sum(_add(db, parse_listing((fetcher.fetch_url(u, "SEBI orders list") or b"").decode("utf-8", "replace"))) for u in LISTS)
    read, todo = 0, db.query(SebiOrder).filter_by(status="new").order_by(SebiOrder.order_date.desc(), SebiOrder.id).limit(limit).all()
    companies = _companies(fetcher) if todo else {}
    for order in todo:
        try:
            _read(companies, order, fetcher)
        except SourceRefused:
            raise
        except Exception as e:                              # a broken PDF: a person can still fill it in
            logger.warning("SEBI order %s could not be read: %s", order.url, e)
            order.status = "needs_manual"
        db.commit()
        read += 1
    presentation_service.forget()
    return {"added": added, "read": read, "waiting": db.query(SebiOrder).filter_by(status="new").count()}


def add_yearly(db: Session, fetcher=None) -> dict:
    from app.ingest.fetch import NSEFetcher
    fetcher = fetcher or NSEFetcher()
    companies, added = _companies(fetcher), 0
    for u in YEARLY:
        raw = fetcher.fetch_url(u, "SEBI yearly summary")
        rows = parse_yearly(raw, u) if raw else []
        for r in rows:
            r["fields"]["symbol"] = companies.get(normalise(r["fields"]["company"])[0], "")
        added += _add(db, rows)
    presentation_service.forget()
    return {"added": added}


def _sebi_url(url: str) -> str:
    u = urlparse(url.strip())
    if u.scheme not in ("http", "https") or u.hostname not in ("www.sebi.gov.in", "sebi.gov.in"):
        raise ValueError("Only links to www.sebi.gov.in can be added.")
    return u._replace(scheme="https").geturl()


def add_link(db: Session, url: str, fetcher=None) -> int:
    """Add one order by the link to its page on sebi.gov.in."""
    from app.ingest.fetch import NSEFetcher
    fetcher, url = fetcher or NSEFetcher(), _sebi_url(url)
    old = db.query(SebiOrder).filter_by(url=url).first()
    if old is not None:
        return old.id
    page = (fetcher.fetch_url(url, "SEBI order") or b"").decode("utf-8", "replace")
    title = re.search(r"<title>(.*?)</title>", page, re.S | re.I)
    day = re.search(r"\b([A-Z][a-z]{2} \d{1,2}, \d{4})\b", page)
    if not title or not day:
        raise ValueError("That page doesn't look like a SEBI order.")
    order = SebiOrder(url=url, title=" ".join(unescape(title[1]).replace("SEBI |", "").split())[:1024],
                      order_date=datetime.strptime(day[1], "%b %d, %Y").date())
    _read(_companies(fetcher), order, fetcher)
    db.add(order)
    db.commit()
    presentation_service.forget()
    return order.id


# ── review ───────────────────────────────────────────────────────────────────
def orders(db: Session) -> list[dict]:
    """Every order, the ones waiting for a decision first."""
    decided = {r.order_id: r for r in db.query(SebiOrderReview)}
    out = []
    for o in db.query(SebiOrder).order_by(SebiOrder.order_date.desc(), SebiOrder.id.desc()):
        f = {**o.fields, **(decided[o.id].fields if o.id in decided else {})}
        out.append({"id": o.id, "order_date": o.order_date.isoformat(), "title": o.title, "url": o.url, "status": o.status, "fields": f,
                    "company": f.get("company", ""), "kind": f.get("kind", ""), "noticees": len(f.get("noticees", []))})
    return sorted(out, key=lambda r: ("proposed", "needs_manual", "new", "confirmed", "rejected").index(r["status"]))


def _rows(order: SebiOrder, f: dict) -> list[dict]:
    """One import row per alert pattern this kind of order can confirm."""
    return [{"order_ref": f["order_ref"], "order_date": order.order_date.isoformat(), "order_url": order.url, "order_type": f["order_type"],
             "symbol": f["symbol"], "exchange": "NSE", "period_start": f["period_start"], "period_end": f["period_end"], "pattern_type": p,
             "outcome": f["outcome"]} for p in KINDS.get(f["kind"], ("", ()))[1]] if f["symbol"] else []


def _checked(fields: dict) -> dict:
    f = {k: str(fields.get(k) or "").strip() for k in ("order_ref", "order_type", "outcome", "company", "symbol", "period_start", "period_end", "kind")}
    f["symbol"], f["noticees"] = f["symbol"].upper(), [without_pan(n).strip() for n in fields.get("noticees", []) if n.strip()]
    if any("ENT-" in x for x in (f["company"], *f["noticees"])):
        raise ValueError("Turn off Presentation mode before deciding: names are hidden now.")
    if not f["order_ref"] or f["order_type"] not in ("interim", "final") or f["outcome"] not in ("confirmed", "dismissed"):
        raise ValueError("Fill in the order number, the order type and the outcome.")
    if f["kind"] and f["kind"] not in KINDS:
        raise ValueError("Choose a kind from the list.")
    try:
        start, end = (date.fromisoformat(f[k]) for k in ("period_start", "period_end"))
    except ValueError:
        raise ValueError("Fill in the period as YYYY-MM-DD.") from None
    if start >= end:
        raise ValueError("The period must end after it starts.")
    return f


def preview(db: Session, order_id: int, fields: dict) -> dict:
    """What confirming would do, without doing it."""
    f = _checked(fields)
    return verdict_service.import_sebi_rows(db, _rows(db.get(SebiOrder, order_id), f), dry_run=True)


def decide(platform, db: Session, order_id: int, confirmed: bool, fields: dict, reviewer: str) -> dict:
    """A person's decision. Permanent, like the verdicts it creates."""
    from app.services import fingerprint_service
    order = db.get(SebiOrder, order_id)
    if not (reviewer or "").strip():
        raise ValueError("Set your name in Settings first: every decision records who made it.")
    if order.status not in OPEN:
        raise ValueError("This order was already decided.")
    f = _checked(fields) if confirmed else {}
    order.status = "confirmed" if confirmed else "rejected"
    db.add(SebiOrderReview(order_id=order.id, decision=order.status, fields=f, reviewer=reviewer.strip()))
    out = {"matched": []}
    if confirmed:
        out = verdict_service.import_sebi_rows(db, _rows(order, f), notes=f"SEBI order confirmed by {reviewer.strip()}")
        db.commit()
        if f["outcome"] == "confirmed":                      # people cleared by SEBI are never linked to each other for it
            network_service.add_order(platform, db, f["order_ref"], order.order_date, f["noticees"], [f["symbol"]] if f["symbol"] else [], order.url)
            fingerprint_service.sync_library(platform, db)
    db.commit()
    presentation_service.forget()
    return {"verdicts": len(out["matched"])}


def noticee_mentions(db: Session, order_id: int) -> list[int]:
    f = db.query(SebiOrderReview).filter_by(order_id=order_id).one().fields
    return sorted(network_service.add_names(db, [(n, "sebi_orders", date.today()) for n in f["noticees"]]).values())


def hidden_names(db: Session) -> set[str]:
    """Every name in the stored orders, for Presentation mode."""
    out = set()
    rows = [(t, f) for t, f in db.query(SebiOrder.title, SebiOrder.fields)] + [("", f) for (f,) in db.query(SebiOrderReview.fields)]
    for title, f in rows:
        out |= {f.get("company") or "", *f.get("noticees", [])}
        for part in re.split(r"(?i)\bin (?:the matter|respect) of\b", title)[1:]:
            out.add(part.strip(" .,-"))
    return {n for n in out if n}
