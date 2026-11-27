"""
app/regulatory_reference.py
============================
Central registry of SEBI PFUTP Regulations 2003 clause references.

SOURCE
------
SEBI (Prohibition of Fraudulent and Unfair Trade Practices Relating to
Securities Market) Regulations, 2003 — Consolidated as of November 2019
amendment.

URL: https://www.sebi.gov.in/legal/regulations/nov-2019/securities-and-exchange-board-of-india-prohibition-of-fraudulent-and-unfair-trade-practices-relating-to-securities-market-regulations-2003_44580.html

RETRIEVAL NOTE
--------------
This file was last updated on 2026-11-14. The clause text below is included
for reference in the SAR export (sebi_report.py). It was NOT independently
verified against the live SEBI document due to network access restrictions at
the time of authoring. All mappings are marked accordingly.

IMPORTANT USAGE CONSTRAINT
---------------------------
This registry is used ONLY in the SAR (Suspicious Activity Report) export
function (app/alerts/sebi_report.py). It is NOT used in:
  - Live alert API responses (/api/live/alerts, /api/live/scan)
  - Dashboard live alert rows or case dossier UI
  - Any JSON field returned to the browser during live scanning

Live alert rows and dossier display only:
  "Unusual activity — a statistical outlier. Not a finding of manipulation."

Clause references in SAR exports are labelled:
  - "Informational only"
  - "Not legal advice"
  - "Not a finding of manipulation"
  - "Requires review by qualified legal counsel before any regulatory submission"
"""

from typing import TypedDict


class RegulationEntry(TypedDict):
    reg: str               # e.g. "Reg 4(2)(a)"
    text: str              # Verbatim or best-effort clause text
    source_url: str        # Authoritative source URL
    note: str              # verification status and caveats


# ---------------------------------------------------------------------------
# PFUTP Regulation 4(2) clause registry
# Keyed by pattern_type as used in Alert.pattern_type
# ---------------------------------------------------------------------------

PFUTP_REGISTRY: dict[str, RegulationEntry] = {
    # Circular trading — Reg 4(2)(n): transactions without intention of
    # change of ownership. Earlier versions cited 4(2)(a); 4(2)(n) is
    # preferred per consolidated Nov-2019 text, but not independently verified.
    "circular_trading": RegulationEntry(
        reg="Reg 4(2)(n)",
        text=(
            "Entering into transactions in securities without intention of "
            "performing it or without intention of change of ownership of such "
            "security."
        ),
        source_url=(
            "https://www.sebi.gov.in/legal/regulations/nov-2019/"
            "securities-and-exchange-board-of-india-prohibition-of-fraudulent-"
            "and-unfair-trade-practices-relating-to-securities-market-"
            "regulations-2003_44580.html"
        ),
        note=(
            "mapping_unverified — SEBI document not independently verified at "
            "authoring time due to network access restrictions. Requires SEBI "
            "text verification by qualified legal counsel before any regulatory "
            "submission."
        ),
    ),
    "coordinated_pump": RegulationEntry(
        reg="Reg 4(2)(a) / Reg 4(2)(e)",
        text=(
            "4(2)(a): Indulge in manipulative or deceptive devices or "
            "contrivances in contravention of the provisions of the Act or the "
            "rules or the regulations made thereunder. "
            "4(2)(e): In a fraudulent or deceptive manner entering into a "
            "connected transaction or series of transactions."
        ),
        source_url=(
            "https://www.sebi.gov.in/legal/regulations/nov-2019/"
            "securities-and-exchange-board-of-india-prohibition-of-fraudulent-"
            "and-unfair-trade-practices-relating-to-securities-market-"
            "regulations-2003_44580.html"
        ),
        note="mapping_unverified — Requires legal counsel review.",
    ),
    "option_pinning": RegulationEntry(
        reg="Reg 4(2)(a) / Reg 4(2)(e)",
        text=(
            "Indulge in manipulative or deceptive devices or contrivances. "
            "Connected transaction or series of transactions by a person "
            "concerned with fraudulent or deceptive trade practice."
        ),
        source_url=(
            "https://www.sebi.gov.in/legal/regulations/nov-2019/"
            "securities-and-exchange-board-of-india-prohibition-of-fraudulent-"
            "and-unfair-trade-practices-relating-to-securities-market-"
            "regulations-2003_44580.html"
        ),
        note="mapping_unverified — Requires legal counsel review.",
    ),
    "oi_concentration": RegulationEntry(
        reg="Reg 4(2)(e)",
        text=(
            "In a fraudulent or deceptive manner entering into a connected "
            "transaction or series of transactions by a person who is concerned "
            "with fraudulent or deceptive trade practice relating to securities."
        ),
        source_url=(
            "https://www.sebi.gov.in/legal/regulations/nov-2019/"
            "securities-and-exchange-board-of-india-prohibition-of-fraudulent-"
            "and-unfair-trade-practices-relating-to-securities-market-"
            "regulations-2003_44580.html"
        ),
        note="mapping_unverified — Requires legal counsel review.",
    ),
    "oi_iv_decoupling": RegulationEntry(
        reg="Reg 4(2)(e)",
        text=(
            "In a fraudulent or deceptive manner entering into a connected "
            "transaction or series of transactions by a person who is concerned "
            "with fraudulent or deceptive trade practice relating to securities."
        ),
        source_url=(
            "https://www.sebi.gov.in/legal/regulations/nov-2019/"
            "securities-and-exchange-board-of-india-prohibition-of-fraudulent-"
            "and-unfair-trade-practices-relating-to-securities-market-"
            "regulations-2003_44580.html"
        ),
        note="mapping_unverified — Requires legal counsel review.",
    ),
    "basis_distortion": RegulationEntry(
        reg="Reg 4(2)(e)",
        text=(
            "In a fraudulent or deceptive manner entering into a connected "
            "transaction or series of transactions by a person who is concerned "
            "with fraudulent or deceptive trade practice relating to securities."
        ),
        source_url=(
            "https://www.sebi.gov.in/legal/regulations/nov-2019/"
            "securities-and-exchange-board-of-india-prohibition-of-fraudulent-"
            "and-unfair-trade-practices-relating-to-securities-market-"
            "regulations-2003_44580.html"
        ),
        note="mapping_unverified — Requires legal counsel review.",
    ),
    "spoofing_layering": RegulationEntry(
        reg="Reg 4(2)(a)",
        text=(
            "Indulge in manipulative or deceptive devices or contrivances in "
            "contravention of the provisions of the Act or the rules or the "
            "regulations made thereunder."
        ),
        source_url=(
            "https://www.sebi.gov.in/legal/regulations/nov-2019/"
            "securities-and-exchange-board-of-india-prohibition-of-fraudulent-"
            "and-unfair-trade-practices-relating-to-securities-market-"
            "regulations-2003_44580.html"
        ),
        note="mapping_unverified — Requires legal counsel review.",
    ),
    # Statistical outlier signals — no regulatory clause mapped
    "volume_spike": RegulationEntry(
        reg="None",
        text="Statistical outlier — not mapped to a specific PFUTP clause.",
        source_url="",
        note="No regulatory mapping. Statistical signal only.",
    ),
    "price_anomaly": RegulationEntry(
        reg="None",
        text="Statistical outlier — not mapped to a specific PFUTP clause.",
        source_url="",
        note="No regulatory mapping. Statistical signal only.",
    ),
    "thin_volume_pump": RegulationEntry(
        reg="None",
        text="Statistical outlier — not mapped to a specific PFUTP clause.",
        source_url="",
        note="No regulatory mapping. Statistical signal only.",
    ),
    "momentum_reversal": RegulationEntry(
        reg="None",
        text="Statistical outlier — not mapped to a specific PFUTP clause.",
        source_url="",
        note="No regulatory mapping. Statistical signal only.",
    ),
    "sustained_volume": RegulationEntry(
        reg="None",
        text="Statistical outlier — not mapped to a specific PFUTP clause.",
        source_url="",
        note="No regulatory mapping. Statistical signal only.",
    ),
}


SAR_DISCLAIMER = (
    "INFORMATIONAL ONLY — NOT LEGAL ADVICE — NOT A FINDING OF MANIPULATION. "
    "Regulatory clause references are provided for informational purposes only. "
    "They are not independently verified against the current SEBI text. "
    "No regulatory submission should be made without review by qualified "
    "legal counsel."
)


def get_regulation_text_for_sar(pattern_type: str) -> str:
    """
    Return a formatted regulatory reference string for SAR export.
    Called ONLY from sebi_report.py — never from live alert API endpoints.

    Returns a string like:
      "SEBI PFUTP Regulations 2003, Reg 4(2)(n) — <clause text> [mapping_unverified]"
    or:
      "No regulatory mapping (statistical signal only)"
    """
    entry = get_regulatory_reference(pattern_type)
    if entry["reg"] == "None" or entry["reg"] == "Unknown":
        return "No regulatory mapping (statistical signal only)"
    return (
        f"SEBI PFUTP Regulations 2003, {entry['reg']} — {entry['text']} "
        f"[{entry['note']}]"
    )


def get_regulatory_reference(pattern_type: str) -> RegulationEntry:
    """
    Return the PFUTP regulatory reference for a given pattern type.

    Called ONLY from sebi_report.py for SAR export generation — never from
    live alert API endpoints.
    """
    if pattern_type in PFUTP_REGISTRY:
        return PFUTP_REGISTRY[pattern_type]
    for key in PFUTP_REGISTRY:
        if pattern_type.startswith(key):
            return PFUTP_REGISTRY[key]
    return RegulationEntry(
        reg="Unknown",
        text="Pattern type not in registry — no regulatory mapping available.",
        source_url="",
        note=(
            "mapping_unverified — pattern type not recognised. "
            "Requires legal counsel review before any regulatory submission."
        ),
    )
