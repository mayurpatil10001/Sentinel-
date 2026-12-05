"""
Core schema.

Design decision: `orders` is the primary surveillance unit, not `trades`.
Spoofing, layering, and quote-stuffing are defined by order behavior
(placed -> cancelled without execution), so if you only store executed
trades you structurally cannot detect them before impact.

All asset classes (equity, index, future, option) share one table with
optional derivative-specific columns, rather than separate tables per
asset class, so cross-asset patterns (e.g. spot-vs-future manipulation)
can be queried in one place.

Schema changelog
----------------
Phase 1 (2026-11-10):
  - Alert: added event_date, last_seen_at, occurrences, source columns.
  - Alert: UniqueConstraint changed from (instrument_id, pattern_type, window_start)
           to (instrument_id, pattern_type, event_date) so dedup works across scans.
  - Instrument: added source column.
  - ScanRun: new table — single source of truth for scheduler activity.
  - OptionChainSnapshot: new table for multi-day OI delta (Phase 3).
"""

# ── PII Configuration ─────────────────────────────────────────────────────────
# Controls whether evidence.py and sebi_report.py return raw account IDs or
# their SHA-256 hashes when generating exportable logs.
#
# Default: True (hashed IDs). Override to False only when:
#   1. An analyst explicitly needs the raw ID to cross-verify against
#      exchange records (SEBI / NSE / BSE verification workflow), AND
#   2. That access is being logged (see app/security/access_log.py).
#
# DESIGN INTENT: The raw account_id column is preserved in the database
# because SEBI/exchange counterpart verification genuinely requires the
# real ID. The point of this flag is to make outputting raw IDs a
# DELIBERATE, LOGGED choice rather than an uncontrolled default leak.
# Anyone calling evidence.py with raw IDs enabled must have a logged
# justification in EvidenceAccessLog.
#
# Label: HEURISTIC default — the right default for most deployments.
# A SEBI investigation unit with direct exchange feed integration may
# legitimately set this to False for their workflow.
EVIDENCE_LOG_USE_HASHED_ID: bool = True

import enum
import uuid
from datetime import datetime, date

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


def gen_uuid() -> str:
    return str(uuid.uuid4())


class InstrumentType(str, enum.Enum):
    EQUITY = "equity"
    PENNY_STOCK = "penny_stock"  # flagged separately so liquidity baselines differ
    INDEX = "index"
    FUTURE = "future"
    OPTION = "option"
    NON_EQUITY = "non_equity"    # ETFs, index / liquid / gold / silver funds, InvITs, REITs, bonds: kept, never alerted


class OrderStatus(str, enum.Enum):
    PLACED = "placed"
    MODIFIED = "modified"
    CANCELLED = "cancelled"
    EXECUTED = "executed"
    PARTIALLY_EXECUTED = "partially_executed"
    REJECTED = "rejected"


class OrderSide(str, enum.Enum):
    BUY = "buy"
    SELL = "sell"


class Instrument(Base):
    """
    One row per tradable instrument. Keeps derivative-specific fields
    (strike, expiry, option_type, underlying) as first-class columns
    instead of stuffing them into a generic metadata blob.
    """

    __tablename__ = "instruments"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    symbol = Column(String(64), nullable=False, index=True)
    exchange = Column(String(16), nullable=False)  # NSE / BSE / MCX
    instrument_type = Column(Enum(InstrumentType), nullable=False)

    # Derivative-specific (null for plain equity)
    underlying_symbol = Column(String(64), nullable=True, index=True)
    strike_price = Column(Float, nullable=True)
    expiry_date = Column(DateTime, nullable=True)
    option_type = Column(String(2), nullable=True)  # CE / PE

    # Liquidity baseline, used to normalize detection thresholds per
    # instrument instead of applying one fixed threshold to everything.
    avg_daily_volume_30d = Column(Float, nullable=True)
    avg_order_size_30d = Column(Float, nullable=True)
    avg_daily_turnover_30d = Column(Float, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)

    # Provenance: how this instrument entered the DB.
    # live_fyers   = imported from live Fyers scan
    # synthetic_demo = seeded for demo/testing (never shown by default in live mode)
    # backtest     = imported as part of a backtest run
    source = Column(String(32), nullable=False, server_default="live_fyers")


class Order(Base):
    """
    Every order lifecycle event: placed, modified, cancelled, executed.
    This is what makes early (pre-impact) detection possible.
    """

    __tablename__ = "orders"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    exchange_order_id = Column(String(64), nullable=False, index=True)
    account_id = Column(String(64), nullable=False, index=True)
    # account_id_hash: salted SHA-256 of account_id. Nullable to allow
    # rows ingested before this column was added (migration-safe additive
    # column). Populated by the ingest layer via pii.hash_account_identifier().
    # HARD RULE #1 compliance: account_id is NOT removed — it is still
    # required for SEBI/exchange counterpart verification.
    account_id_hash = Column(String(64), nullable=True, index=True)
    instrument_id = Column(String(36), ForeignKey("instruments.id"), nullable=False)

    side = Column(Enum(OrderSide), nullable=False)
    status = Column(Enum(OrderStatus), nullable=False, index=True)
    price = Column(Float, nullable=False)
    quantity = Column(Integer, nullable=False)
    filled_quantity = Column(Integer, default=0)

    session = Column(String(16), nullable=True)  # e.g. "pre-open", "normal", "closing"
    timestamp = Column(DateTime, nullable=False, index=True)
    exchange = Column(String(16), nullable=False)

    instrument = relationship("Instrument")


class Trade(Base):
    """
    Executed trades — derived from matched orders. Kept for
    completed-trade analytics (pump & dump, circular trading) but is
    NOT the primary detection input for spoofing/layering.
    """

    __tablename__ = "trades"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    buy_order_id = Column(String(36), ForeignKey("orders.id"), nullable=True)
    sell_order_id = Column(String(36), ForeignKey("orders.id"), nullable=True)
    instrument_id = Column(String(36), ForeignKey("instruments.id"), nullable=False)
    # account_id_hash: same convention as Order.account_id_hash — nullable
    # for migration safety. Trades derived from Orders inherit the hash.
    account_id_hash = Column(String(64), nullable=True, index=True)

    price = Column(Float, nullable=False)
    quantity = Column(Integer, nullable=False)
    timestamp = Column(DateTime, nullable=False, index=True)
    exchange = Column(String(16), nullable=False)

    instrument = relationship("Instrument")


class Alert(Base):
    """
    A detection result. Deliberately separates the *score* from the
    *evidence* — evidence_log_ref points to the raw order/trade slice
    that a regulator can independently verify, rather than asking them
    to trust the score alone.

    Dedup key: (instrument_id, pattern_type, event_date).
    event_date is the trading date the anomaly refers to (date only,
    Asia/Kolkata convention), NOT the wall-clock time the scan ran.
    This prevents duplicate rows when the same day is re-scanned.

    On re-detection of an existing alert, callers must UPDATE:
        last_seen_at = now
        occurrences  += 1
        severity/score only if they increased
    Never insert a new row for the same (instrument, pattern, event_date).
    """

    __tablename__ = "alerts"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    instrument_id = Column(String(36), ForeignKey("instruments.id"), nullable=False)
    pattern_type = Column(String(64), nullable=False, index=True)  # e.g. "volume_spike"
    severity = Column(String(16), nullable=False)  # low/medium/high/critical
    score = Column(Float, nullable=False)  # 0-1, heuristic score from the triggering detector
    # ML anomaly score. Always None today: there is no ML model (the serialized
    # Isolation Forest was removed — audit E10/E11). Reserved for Nirikshak AI
    # (build prompt Phases 3-7). Column kept so existing DBs need no migration.
    ml_anomaly_score = Column(Float, nullable=True)
    score_method = Column(String(32), nullable=True)  # 'rule_only' (older rows: 'heuristic' / 'rule_score_rescaling')

    accounts_involved = Column(JSON, nullable=False)  # list of account_ids
    window_start = Column(DateTime, nullable=False)   # 09:15 IST of event_date (kept for compat)
    window_end = Column(DateTime, nullable=False)     # 15:30 IST of event_date

    # Dedup key: the trading date this anomaly refers to (IST, Date only).
    # NOT NULL — every alert must have a date.  The ingest layer derives this
    # from window_start converted to IST; demo generators use the trade date.
    # Migration: existing rows with NULL are back-filled by init_db() below.
    event_date = Column(Date, nullable=False, index=True)

    # Phase 1: re-detection tracking — updated on every scan that fires for
    # the same (instrument, pattern, event_date) rather than inserting a new row.
    last_seen_at = Column(DateTime, nullable=True)  # UTC, updated on every re-detection
    occurrences = Column(Integer, nullable=False, server_default="1", default=1)

    explanation = Column(String(4096), nullable=False)  # human-readable reasoning

    # Phase 4: provenance — where this alert came from.
    # live_fyers   = real Fyers scan; live_upstox = real scan whose data Upstox served
    # eod_history  = end-of-day history scan
    # synthetic_demo = seeded demo data
    # backtest     = generated by backtest run
    source = Column(String(32), nullable=False, server_default="live_fyers")

    detected_at = Column(DateTime, default=datetime.utcnow)
    # Nirikshak AI assessment (build-prompt Phase 5); recomputed when the AI KB version changes
    ai_probability = Column(Float, nullable=True)
    ai_status = Column(String(32), nullable=True)
    ai_kb_version = Column(Integer, nullable=True)
    ai_explanation = Column(String(4096), nullable=True)
    ai_scored_at = Column(DateTime, nullable=True)
    # bulk-deal alerts: how many clients the explanation lists (occurrences counts re-detections)
    clients_count = Column(Integer, nullable=True)
    ai_trained_n = Column(Integer, nullable=True)        # verdicts the pattern's model had learned from
    status = Column(String(16), default="open")  # open/investigating/escalated/closed
    escalated_to_sebi = Column(Boolean, default=False)

    instrument = relationship("Instrument")

    # Dedup constraint keyed on event_date (the trading session), not window_start
    # (the wall-clock time). Without this, every 5-minute scan inserts a new row
    # for the same event because window_start = now - 6h never repeats.
    # With this, the second INSERT raises IntegrityError → caller treats as
    # "already exists, increment occurrences".
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "pattern_type",
            "event_date",
            name="uq_alert_instrument_pattern_eventdate",
        ),
    )


# ---------------------------------------------------------------------------
# AlertStatusEvent — one row per alert lifecycle change (the status audit trail)
# ---------------------------------------------------------------------------

class AlertMarketData(Base):
    """The exact broker data (candles, quotes) a live alert was computed from; one row per created / re-scored alert."""

    __tablename__ = "alert_market_data"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    alert_id = Column(String(36), ForeignKey("alerts.id"), nullable=False, index=True)
    recorded_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    payload = Column(JSON, nullable=False)


class AlertStatusEvent(Base):
    """
    Append-only history of an alert's lifecycle. Every status change goes
    through app.alerts.manager.escalate_alert(), which enforces the allowed
    transitions, requires a reason, requires an `outcome` when closing, and
    writes one row here. Closing outcomes (confirmed_manipulation /
    false_positive / inconclusive) are the seed of Phase 3 verdicts.

    kind = "transition" for real changes; "legacy_note" for notes that older
    versions appended to Alert.explanation (moved here by the migration, with
    from/to status unknown).
    """

    __tablename__ = "alert_status_events"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    alert_id = Column(String(36), ForeignKey("alerts.id"), nullable=False, index=True)
    kind = Column(String(16), nullable=False, default="transition")
    from_status = Column(String(16), nullable=True)
    to_status = Column(String(16), nullable=True)
    reason = Column(String(4096), nullable=False)
    outcome = Column(String(32), nullable=True)   # only on → closed
    actor = Column(String(128), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


# ---------------------------------------------------------------------------
# SchedulerLock — cross-process lease so only one process runs scheduled scans
# ---------------------------------------------------------------------------

class DailyCycleRun(Base):
    """
    One row per trading date: the daily self-adaptation cycle runs at most
    once per date across all processes. A process claims the date (INSERT,
    unique trade_date) before running; status running → done | failed.
    A running claim whose heartbeat is older than the TTL (crashed process)
    or a failed one can be reclaimed.
    """

    __tablename__ = "daily_cycle_runs"

    trade_date = Column(Date, primary_key=True)
    owner = Column(String(128), nullable=False)        # host:pid:random (app.scheduler.OWNER)
    status = Column(String(16), nullable=False)        # running | done | failed
    started_at = Column(DateTime, nullable=False)      # UTC
    heartbeat_at = Column(DateTime, nullable=False)    # UTC
    finished_at = Column(DateTime, nullable=True)
    detail = Column(String(1024), nullable=False, default="")


class SchedulerLock(Base):
    """
    One row per named lease (today only "scan"). The process whose `owner`
    is stored here, with a heartbeat newer than the lease TTL (2 x the scan
    interval), is the only one allowed to run scheduled scans. A process
    that dies simply stops heartbeating; another takes over after the TTL.
    """

    __tablename__ = "scheduler_lock"

    name = Column(String(32), primary_key=True)
    owner = Column(String(128), nullable=False)       # host:pid:random
    heartbeat_at = Column(DateTime, nullable=False)   # UTC


# ---------------------------------------------------------------------------
# ScanRun — single source of truth for "is processing happening?"
# ---------------------------------------------------------------------------

class ScanRun(Base):
    """
    One row per scheduler invocation (or manual trigger). Written at the END
    of every scan, including skipped runs (e.g. token missing, outside hours).

    This is the only honest answer to "when did detection last run, and what
    happened?" — the dashboard must read this table, not an in-memory dict.
    """

    __tablename__ = "scan_runs"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    started_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime, nullable=True)
    # "intraday" = scheduled during market hours
    # "eod"      = end-of-day scan triggered after 15:30 IST
    # "manual"   = triggered via API endpoint
    mode = Column(String(16), nullable=False)  # intraday|eod|manual
    symbols_scanned = Column(Integer, nullable=False, default=0)
    symbols_failed = Column(Integer, nullable=False, default=0)
    detections = Column(Integer, nullable=False, default=0)   # raw detector hits
    alerts_created = Column(Integer, nullable=False, default=0)  # new rows inserted
    alerts_updated = Column(Integer, nullable=False, default=0)  # occurrences incremented
    # "ok"      = completed normally
    # "skipped" = not authenticated, outside hours, or holiday
    # "error"   = unexpected exception
    status = Column(String(16), nullable=False)
    basis_checks = Column(Integer, nullable=True)   # index futures checks that ran (of 3)
    error_summary = Column(String(1024), nullable=True)
    # Last bar timestamp used for detection (None if skipped before data fetch)
    data_as_of = Column(DateTime, nullable=True)
    # which market-data provider served each data type ({"served": {...}, "fallbacks": [...]}, JSON)
    providers = Column(Text, nullable=True)
    # cross-provider LTP check: ok | degraded | unchecked; detail names the symbols that disagree
    data_quality = Column(String(16), nullable=True)
    data_quality_detail = Column(String(1024), nullable=True)


class ClosingAuctionSnapshot(Base):
    """NSE closing-auction (CAS, from 3 Aug 2026) indicative values from Upstox full quotes, stored per scan."""
    __tablename__ = "closing_auction_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    scan_run_id = Column(String(36), nullable=True, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    captured_at = Column(DateTime, nullable=False)          # quote timestamp (IST, naive)
    provider = Column(String(16), nullable=False, default="upstox")
    ltp = Column(Float, nullable=True)
    prev_close = Column(Float, nullable=True)
    indicative_equilibrium_price = Column(Float, nullable=True)
    indicative_equilibrium_quantity = Column(Integer, nullable=True)
    indicative_imbalance_quantity_total = Column(Integer, nullable=True)
    indicative_imbalance_quantity_market = Column(Integer, nullable=True)
    reference_price = Column(Float, nullable=True)


# ---------------------------------------------------------------------------
# OptionChainSnapshot — raw option chain stored on every scan
# ---------------------------------------------------------------------------

class OptionChainSnapshot(Base):
    """
    One row per strike/type per scan. Fyers provides only the CURRENT OI at
    the moment of the call; there is no historical OI endpoint. By storing
    snapshots on every scan we can compute OI delta between scans.

    NOTE: OI change computed from these snapshots is an approximation —
    it reflects change between our scan intervals, not tick-level OI changes.
    The UI must say so explicitly.
    """

    __tablename__ = "option_chain_snapshots"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    scan_run_id = Column(String(36), ForeignKey("scan_runs.id"), nullable=True)
    snapshot_at = Column(DateTime, nullable=False, index=True)  # UTC
    underlying = Column(String(32), nullable=False, index=True)  # e.g. "NIFTY50"
    expiry = Column(Date, nullable=False)
    strike = Column(Float, nullable=False)
    option_type = Column(String(2), nullable=False)  # CE or PE
    oi = Column(Integer, nullable=True)
    volume = Column(Integer, nullable=True)
    ltp = Column(Float, nullable=True)
    iv = Column(Float, nullable=True)  # implied volatility, if returned by broker


# ---------------------------------------------------------------------------
# Nirikshak AI (build prompt Phase 3): frozen feature snapshots, the append-only
# verdict log, and the case table rebuilt from effective verdicts.
# ---------------------------------------------------------------------------

class AlertFeatures(Base):
    """Feature snapshot frozen when the alert was created (learning never recomputes features)."""

    __tablename__ = "alert_features"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    alert_id = Column(String(36), ForeignKey("alerts.id"), nullable=False, unique=True)
    schema_version = Column(Integer, nullable=False)
    features = Column(JSON, nullable=False)        # list of floats (NaN stored as null)
    feature_names = Column(JSON, nullable=False)
    context = Column(JSON, nullable=False)         # instrument_type, liquidity_bucket, dte, session, source, l3 winner
    history = Column(JSON, nullable=False, default=list)   # later snapshots on dedup updates (first one kept)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Verdict(Base):
    """
    Append-only: the ORM refuses UPDATE and DELETE (see the event listeners below). Corrections are new
    rows with supersedes_verdict_id. Labels come only from analysts or SEBI orders — never from the engine.
    """

    __tablename__ = "verdicts"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    alert_id = Column(String(36), ForeignKey("alerts.id"), nullable=False, index=True)
    label = Column(String(32), nullable=False)       # confirmed_manipulation | false_positive | inconclusive
    source = Column(String(16), nullable=False)      # analyst | sebi_order
    reviewer = Column(String(128), nullable=False)
    weight = Column(Float, nullable=False)
    sebi_order_ref = Column(String(128), nullable=True)
    sebi_order_date = Column(Date, nullable=True)
    sebi_order_url = Column(String(512), nullable=True)
    notes = Column(String(4096), nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    supersedes_verdict_id = Column(String(36), ForeignKey("verdicts.id"), nullable=True)


class Case(Base):
    """One row per alert with an effective (non-superseded, trainable or not) verdict; rebuilt from the log."""

    __tablename__ = "cases"

    alert_id = Column(String(36), ForeignKey("alerts.id"), primary_key=True)
    features = Column(JSON, nullable=False)
    feature_names = Column(JSON, nullable=False)
    context = Column(JSON, nullable=False)
    label = Column(String(32), nullable=False)
    weight = Column(Float, nullable=False)
    pattern_type = Column(String(64), nullable=False)
    instrument_id = Column(String(36), nullable=False)
    event_date = Column(Date, nullable=True)
    verdict_id = Column(String(36), nullable=False)


class KbVersion(Base):
    """AI knowledge-base event log (build-prompt Phases 5-6): one row per change, never edited."""

    __tablename__ = "kb_versions"

    version = Column(Integer, primary_key=True, autoincrement=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    event_type = Column(String(32), nullable=False, index=True)
    actor = Column(String(128), nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    evidence = Column(JSON, nullable=False, default=list)       # verdict ids
    metrics_before = Column(JSON, nullable=True)
    metrics_after = Column(JSON, nullable=True)


class KbSnapshot(Base):
    """Full JSON engine state every 50 KB versions, to speed up rebuild (never needed for correctness)."""

    __tablename__ = "kb_snapshots"

    version = Column(Integer, primary_key=True, autoincrement=False)
    state = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class DetectorCandidate(Base):
    """
    Near-miss (build-prompt Phase 6): a detector check whose key value reached >= 70 % of its threshold but
    did not fire. NOT an alert and never shown as one. Analysts may review a random sample; a review is
    written once and never changed. This is how the engine can learn a threshold is too strict.
    """

    __tablename__ = "detector_candidates"
    __table_args__ = (UniqueConstraint("symbol", "threshold_name", "event_date", name="uq_candidate_symbol_day"),)

    id = Column(String(36), primary_key=True, default=gen_uuid)
    symbol = Column(String(64), nullable=False, index=True)
    # NULL for end-of-day scrips that have no instrument row (they are identified by symbol)
    instrument_id = Column(String(36), ForeignKey("instruments.id"), nullable=True, index=True)
    pattern_type = Column(String(64), nullable=False)
    threshold_name = Column(String(64), nullable=False)
    segment = Column(String(64), nullable=False)
    value = Column(Float, nullable=False)
    threshold_value = Column(Float, nullable=False)
    event_date = Column(Date, nullable=False)
    evidence = Column(JSON, nullable=False, default=dict)
    source = Column(String(32), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    review_label = Column(String(32), nullable=True)     # confirmed_manipulation | false_positive | inconclusive
    reviewer = Column(String(128), nullable=True)
    review_notes = Column(String(4096), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)


class VerdictImmutable(Exception):
    pass


from sqlalchemy import event as _sa_event  # noqa: E402


@_sa_event.listens_for(Verdict, "before_update")
def _verdict_no_update(mapper, connection, target):
    raise VerdictImmutable("verdicts are append-only: write a new verdict with supersedes_verdict_id instead")


@_sa_event.listens_for(Verdict, "before_delete")
def _verdict_no_delete(mapper, connection, target):
    raise VerdictImmutable("verdicts are append-only and are never deleted")


class EntityMention(Base):
    """One disclosed name. The network graph and its clusters refer to it by id, never by name."""

    __tablename__ = "entity_mentions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    raw_name = Column(String(512), nullable=False, unique=True)
    base_name = Column(String(512), nullable=False)              # without legal suffixes
    legal_form = Column(String(16), nullable=False)
    block = Column(String(32), nullable=False, index=True)       # blocking key for matching
    entity_id = Column(Integer, nullable=False, index=True)      # id of the entity's first mention (replayed from the events)
    everyday = Column(Boolean, nullable=False, default=False)    # trades many stocks in and out daily
    source = Column(String(64), nullable=False)
    first_seen = Column(Date, nullable=False)


class EntityResolutionEvent(Base):
    """Append-only log of matching decisions: new_entity, auto_merge, review, merge, keep_separate, unmerge."""

    __tablename__ = "entity_resolution_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    kind = Column(String(32), nullable=False)
    payload = Column(JSON, nullable=False)
    actor = Column(String(128), nullable=False, default="engine")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class NetworkCluster(Base):
    """Current clusters of connected entities (derived; rebuilt from the disclosures)."""

    __tablename__ = "network_clusters"

    id = Column(Integer, primary_key=True, autoincrement=True)
    data = Column(JSON, nullable=False)                          # members (entity ids), stock_names and features
    score = Column(Float, nullable=False, default=0.0)
    last_day = Column(Date, nullable=False)


class NetworkDay(Base):
    """A day whose disclosures are in the graph."""

    __tablename__ = "network_days"

    day = Column(Date, primary_key=True)
    links = Column(Integer, nullable=False)


class SebiOrder(Base):
    """A published SEBI order and what was read from it. Nothing here is used until a person confirms it."""

    __tablename__ = "sebi_orders"

    id = Column(Integer, primary_key=True, autoincrement=True)
    url = Column(String(1024), nullable=False, unique=True)
    title = Column(String(1024), nullable=False)
    order_date = Column(Date, nullable=False, index=True)
    status = Column(String(16), nullable=False, default="new")   # new, proposed, needs_manual, confirmed, rejected
    fields = Column(JSON, nullable=False, default=dict)          # extracted, without tax IDs


class SebiOrderReview(Base):
    """Append-only log of people's decisions on SEBI orders; the fingerprint library is rebuilt from it."""

    __tablename__ = "sebi_order_reviews"

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(Integer, ForeignKey("sebi_orders.id"), nullable=False, unique=True)
    decision = Column(String(16), nullable=False)                # confirmed, rejected
    fields = Column(JSON, nullable=False)
    reviewer = Column(String(128), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Fingerprint(Base):
    """Library of past cases (derived: confirmed SEBI orders and confirmed verdicts)."""

    __tablename__ = "fingerprints"

    ref = Column(String(64), primary_key=True)                   # sebi:<order id> or verdict:<alert id>
    label = Column(String(256), nullable=False)
    symbol = Column(String(64), nullable=False)
    kind = Column(String(64), nullable=False)
    start = Column(Date, nullable=False)
    end = Column(Date, nullable=False)
    known_on = Column(Date, nullable=False)                      # a case is only matched with days after this one
    status = Column(String(16), nullable=False)                  # confirmed, needs_prices, no_price_data
    url = Column(String(1024), nullable=False, default="")
    data = Column(JSON, nullable=False, default=dict)            # seq, profile, rotation, mentions


class ForecastWatch(Base):
    """Stocks a person added to the live scan from the risk forecast. Adds and removes are in the audit log."""

    __tablename__ = "forecast_watch"

    symbol = Column(String(32), primary_key=True)
    added_by = Column(String(128), nullable=False)
    added_at = Column(DateTime, nullable=False, default=datetime.utcnow)


@_sa_event.listens_for(SebiOrderReview, "before_update")
@_sa_event.listens_for(SebiOrderReview, "before_delete")
@_sa_event.listens_for(EntityResolutionEvent, "before_update")
@_sa_event.listens_for(EntityResolutionEvent, "before_delete")
def _resolution_log_is_append_only(mapper, connection, target):
    raise VerdictImmutable(f"{target.__tablename__} is append-only")
