from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class AlertOut(BaseModel):
    id: str
    instrument_symbol: str
    exchange: str
    pattern_type: str
    severity: str
    # heuristic_score: z-score / volume-ratio normalized to [0,1] by the triggering detector.
    # This is NOT an ML confidence — it is a hand-coded statistical threshold formula.
    score: float
    # ml_anomaly_score: always None — there is no ML model (serialized Isolation
    # Forest removed, audit E10/E11). Reserved for Nirikshak AI (Phases 3-7).
    ml_anomaly_score: Optional[float] = None
    # score_method: how the score was computed ('rule_only')
    score_method: str = "rule_only"
    # True when the stored row carries a score from the removed legacy model (shown as "— (removed legacy model)")
    legacy_ml_score: bool = False
    accounts_involved: list
    window_start: datetime
    window_end: datetime
    explanation: str
    status: str
    escalated_to_sebi: bool
    # Phase 4: provenance fields — always present in API response.
    # source values: live_fyers | eod_history | synthetic_demo | backtest
    source: str = "live_fyers"
    event_date: Optional[str] = None      # ISO date string, e.g. "2026-11-10"
    occurrences: int = 1
    clients_count: Optional[int] = None   # bulk-deal alerts: clients listed in the explanation
    last_seen_at: Optional[datetime] = None
    # UI badge: "SAMPLE DATA" if source == "synthetic_demo"
    is_sample_data: bool = False
    # Nirikshak AI (verdict learning): estimated probability an analyst/SEBI would confirm, or None while the
    # pattern has too few verdicts (ai_status "insufficient_evidence").
    ai_probability: Optional[float] = None
    ai_status: Optional[str] = None
    ai_kb_version: Optional[int] = None
    ai_trained_n: Optional[int] = None
    ai_explanation: Optional[str] = None

    class Config:
        from_attributes = True


class EvidenceRowOut(BaseModel):
    order_id: str
    exchange_order_id: str
    account_id: str
    side: str
    status: str
    price: float
    quantity: int
    filled_quantity: int
    session: Optional[str]
    exchange: str
    timestamp: str


class EvidenceLogOut(BaseModel):
    alert_id: str
    pattern_type: str
    instrument_symbol: str
    exchange: str
    window_start: str
    window_end: str
    accounts_involved: list
    severity: str
    score: float
    explanation: str
    rows: list[EvidenceRowOut]
    generated_at: str
    disclaimer: str


class DetectionRunRequest(BaseModel):
    instrument_id: str
    window_minutes: int = 15


class EscalateRequest(BaseModel):
    new_status: str          # open | investigating | escalated | closed
    notes: str = ""


class DraftSAROut(BaseModel):
    case_reference: str
    alert_id: str
    generated_at: str
    is_draft: bool
    header: dict
    subject: dict
    suspected_pattern: dict
    evidence: dict
    accounts_involved: list
    methodology: str
    limitations: str
    recommended_action: str
    text_document: str       # full plain-text SAR for download/filing


class InstrumentOut(BaseModel):
    id: str
    symbol: str
    exchange: str
    instrument_type: str
    underlying_symbol: Optional[str] = None
    strike_price: Optional[float] = None
    expiry_date: Optional[str] = None
    option_type: Optional[str] = None
    avg_daily_volume_30d: Optional[float] = None
    avg_order_size_30d: Optional[float] = None
    avg_daily_turnover_30d: Optional[float] = None
    # Computed from recent alerts
    last_alert_severity: Optional[str] = None   # max severity in last 24 h, or None
    last_alert_pattern: Optional[str] = None
    open_alert_count: int = 0

    class Config:
        from_attributes = True


class InstrumentDetailOut(InstrumentOut):
    """Same as InstrumentOut — kept separate so we can add fields later."""
    pass


class AccessLogEntryOut(BaseModel):
    id: str
    alert_id: str
    accessed_by: str
    accessed_at: str
    used_raw_ids: bool
    evidence_row_count: int
    source_ip: Optional[str] = None

    class Config:
        from_attributes = True
