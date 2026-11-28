"""
Spoofing / Layering detector.

Definition being detected:
  An account (or coordinated group of accounts) places large order(s)
  on one side of the book to move the price or create a false
  impression of demand/supply, then cancels before execution —
  optionally executing a smaller genuine order on the OPPOSITE side
  to profit from the price move it caused.

Why this is "early stage": it fires on the CANCELLED ORDER PATTERN,
before any (or before most) of the manipulative volume ever becomes a
trade. This is the core reason Sentinel is order-level, not trade-level.

Liquidity normalization: an account placing 5x its usual order size in
a penny stock is a much stronger signal than the same absolute
quantity in a liquid large-cap. We normalize against the instrument's
own avg_order_size_30d baseline rather than a fixed absolute threshold.
"""

import heapq
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional, Sequence

from app.db.models import Order, OrderStatus, OrderSide, Instrument


@dataclass
class SpoofingSignal:
    account_id: str
    instrument_symbol: str
    exchange: str
    window_start: datetime
    window_end: datetime
    cancel_ratio: float          # fraction of order value cancelled vs placed
    size_multiple: float         # order size vs instrument's normal avg order size
    price_impact_pct: Optional[float]  # market move while spoof orders rested; None = not measurable
    opposite_side_executed: bool # did they profit-trade the other side
    score: float                 # 0-1 composite
    severity: str
    order_ids: list = field(default_factory=list)
    explanation: str = ""


# Thresholds — deliberately conservative to keep precision high in v1.
# These should be tuned against real/backtested data (see README roadmap).
MIN_CANCEL_RATIO = 0.85          # >=85% of placed order value cancelled
MIN_SIZE_MULTIPLE = 3.0          # order size >= 3x instrument's normal average
MIN_PRICE_IMPACT_PCT = 0.5       # market moved >=0.5% toward the spoof side while orders rested
WINDOW_MINUTES = 15               # look at rolling windows of this length
WINDOW_STEP_FRACTION = 3         # windows start every WINDOW_MINUTES / 3 (they overlap)


def _severity_from_score(score: float) -> str:
    if score >= 0.85:
        return "critical"
    if score >= 0.65:
        return "high"
    if score >= 0.45:
        return "medium"
    return "low"


# A market price observation: (timestamp, trade price).
MarketPrice = tuple[datetime, float]


class MarketTape(list):
    """
    A list of (timestamp, price) sorted by time, with its timestamp index
    built once. run_spoofing_detection checks many windows against the same
    tape; rebuilding the index per window made large runs quadratic.
    """

    def __init__(self, prices=()):
        super().__init__(prices)
        self.times = [p[0] for p in self]


def market_prices_from_orders(
    orders: Sequence[Order], exclude_account: Optional[str] = None,
) -> MarketTape:
    """
    Executed order events as the instrument's trade tape, sorted by time.
    Pass exclude_account to drop that account's own fills, so a spoofer's
    limit prices or profit-taking trade can't count as market impact.
    """
    return MarketTape(sorted(
        ((o.timestamp, o.price) for o in orders
         if o.status == OrderStatus.EXECUTED and o.price and o.price > 0
         and o.account_id != exclude_account),
        key=lambda p: p[0],
    ))


def _market_impact_pct(
    prices: Sequence[MarketPrice],
    spoof_side: OrderSide,
    rest_start: datetime,
    rest_end: datetime,
) -> Optional[float]:
    """
    How far the MARKET moved toward the spoof side while the orders rested.

    Reference = the last trade at or before the first cancelled order was
    placed. During = trades after that, up to the last cancellation. A BUY
    wall should lift prices (use the high); a SELL wall should push them down
    (use the low). Moves against the spoof side count as 0.

    Returns None if there is no reference trade or no trade while resting.
    """
    times = getattr(prices, "times", None) or [p[0] for p in prices]
    i = bisect_right(times, rest_start)
    if i == 0 or prices[i - 1][1] <= 0:
        return None
    ref = prices[i - 1][1]

    during = [p[1] for p in prices[i:bisect_right(times, rest_end)]]
    if not during:
        return None

    if spoof_side == OrderSide.BUY:
        move = (max(during) - ref) / ref
    else:
        move = (ref - min(during)) / ref
    return max(0.0, move * 100)


def detect_spoofing_for_account(
    orders: list[Order],
    instrument: Instrument,
    window_start: datetime,
    window_end: datetime,
    market_prices: Optional[Sequence[MarketPrice]] = None,
) -> Optional[SpoofingSignal]:
    """
    orders: all order EVENTS for ONE account in ONE instrument within the
    window, already sorted by timestamp ascending. Each order lifecycle
    (placed -> modified -> cancelled/executed) may appear as multiple event
    rows sharing the same exchange_order_id — we resolve each order to its
    FINAL state before computing ratios, so a placed+cancelled pair isn't
    double-counted as two distinct orders.

    market_prices: (timestamp, price) trades in the instrument by OTHER
    participants during the window (see market_prices_from_orders). The
    account's own limit prices are never used as impact. If no market prices
    are given, or none fall around the resting period, price_impact_pct is
    None: the price-impact condition and its score weight are skipped and the
    explanation says impact was not measured.
    """
    if not orders:
        return None

    account_id = orders[0].account_id

    # Resolve each distinct order (by exchange_order_id) to its latest event.
    latest_by_order: dict[str, Order] = {}
    for o in orders:
        prev = latest_by_order.get(o.exchange_order_id)
        if prev is None or o.timestamp >= prev.timestamp:
            latest_by_order[o.exchange_order_id] = o
    resolved_orders = list(latest_by_order.values())

    placed_value = sum(o.price * o.quantity for o in resolved_orders)
    cancelled_value = sum(
        o.price * o.quantity
        for o in resolved_orders
        if o.status == OrderStatus.CANCELLED
    )
    if placed_value == 0:
        return None

    cancel_ratio = cancelled_value / placed_value

    baseline_size = instrument.avg_order_size_30d or 1.0
    max_order_qty = max(o.quantity for o in resolved_orders)
    size_multiple = max_order_qty / baseline_size if baseline_size > 0 else 0.0

    cancelled_orders = [o for o in resolved_orders if o.status == OrderStatus.CANCELLED]
    price_impact_pct: Optional[float] = None
    if cancelled_orders and market_prices:
        first_seen: dict[str, datetime] = {}
        for o in orders:
            first_seen.setdefault(o.exchange_order_id, o.timestamp)
        buy_value = sum(o.price * o.quantity for o in cancelled_orders if o.side == OrderSide.BUY)
        sell_value = sum(o.price * o.quantity for o in cancelled_orders if o.side == OrderSide.SELL)
        spoof_side = OrderSide.BUY if buy_value >= sell_value else OrderSide.SELL
        rest_start = min(first_seen[o.exchange_order_id] for o in cancelled_orders)
        rest_end = max(o.timestamp for o in cancelled_orders)
        price_impact_pct = _market_impact_pct(market_prices, spoof_side, rest_start, rest_end)

    # Did they execute meaningfully on the opposite side of the cancelled bulk?
    cancelled_sides = {
        o.side for o in resolved_orders if o.status == OrderStatus.CANCELLED
    }
    executed_orders = [
        o for o in resolved_orders if o.status == OrderStatus.EXECUTED
    ]
    opposite_side_executed = any(
        e.side != s for e in executed_orders for s in cancelled_sides
    )

    passes_threshold = (
        cancel_ratio >= MIN_CANCEL_RATIO
        and size_multiple >= MIN_SIZE_MULTIPLE
        and (price_impact_pct is None or price_impact_pct >= MIN_PRICE_IMPACT_PCT)
    )
    if not passes_threshold:
        return None

    # Composite score: weight cancel behavior heaviest, since that's the
    # defining feature; size and price impact confirm intent/effect;
    # profiting on the opposite side is an aggravating factor, not required.
    score = min(
        1.0,
        0.45 * min(cancel_ratio, 1.0)
        + 0.25 * min(size_multiple / 10.0, 1.0)
        # No measurable impact → no impact credit (score is not re-normalised up).
        + (0.20 * min(price_impact_pct / 5.0, 1.0) if price_impact_pct is not None else 0.0)
        + (0.10 if opposite_side_executed else 0.0),
    )

    explanation = (
        f"Account {account_id} placed orders totaling {placed_value:,.0f} in value "
        f"for {instrument.symbol} ({instrument.exchange}), then cancelled "
        f"{cancel_ratio*100:.1f}% of that value. Peak order size was "
        f"{size_multiple:.1f}x the instrument's 30-day average order size. "
    )
    if price_impact_pct is None:
        explanation += (
            "Price impact was NOT measured: no market trades by other participants "
            "were available around the resting period, so this signal rests on "
            "cancellation and size alone. Severity capped: no market price data "
            "(without impact the score cannot exceed 0.80, so it is never critical)."
        )
    else:
        explanation += (
            f"The market price (trades by other participants) moved "
            f"{price_impact_pct:.2f}% toward the cancelled orders' side while they were resting."
        )
    if opposite_side_executed:
        explanation += (
            " The account also executed trades on the opposite side of the "
            "cancelled orders, consistent with profiting from the price move "
            "it caused."
        )

    return SpoofingSignal(
        account_id=account_id,
        instrument_symbol=instrument.symbol,
        exchange=instrument.exchange,
        window_start=window_start,
        window_end=window_end,
        cancel_ratio=cancel_ratio,
        size_multiple=size_multiple,
        price_impact_pct=price_impact_pct,
        opposite_side_executed=opposite_side_executed,
        score=score,
        severity=_severity_from_score(score),
        # One id per distinct order (its final-state event), not one per event row.
        order_ids=[o.id for o in resolved_orders],
        explanation=explanation,
    )


class _WindowState:
    """
    Running aggregates for one sliding window over ONE account's events.

    Each event enters once (add) and leaves once (remove), in time order.
    Per exchange_order_id the window keeps its events oldest→newest; the
    newest one is that order's resolved state, exactly as
    detect_spoofing_for_account resolves it. Totals cover resolved orders:
    placed value, cancelled value, and the max quantity (heap with lazy
    deletion).
    """

    def __init__(self):
        self.by_order: dict = {}
        self.placed = 0.0
        self.cancelled = 0.0
        self.qty_count: dict = {}
        self.qty_heap: list = []

    def _count(self, ev, sign: int) -> None:
        _ts, _eoid, cancelled, value, qty = ev
        self.placed += sign * value
        if cancelled:
            self.cancelled += sign * value
        n = self.qty_count.get(qty, 0) + sign
        self.qty_count[qty] = n
        if sign > 0 and n == 1:
            heapq.heappush(self.qty_heap, -qty)

    def add(self, ev) -> None:
        events = self.by_order.setdefault(ev[1], deque())
        if events:
            self._count(events[-1], -1)   # previous resolved state is replaced
        events.append(ev)
        self._count(ev, +1)

    def remove(self, ev) -> None:
        events = self.by_order[ev[1]]
        events.popleft()                  # ev is the oldest event in the window
        if not events:                    # it was also the resolved state
            self._count(ev, -1)
            del self.by_order[ev[1]]

    def max_qty(self) -> int:
        while self.qty_heap and self.qty_count.get(-self.qty_heap[0], 0) <= 0:
            heapq.heappop(self.qty_heap)
        return -self.qty_heap[0] if self.qty_heap else 0


def run_spoofing_detection(
    all_orders: list[Order],
    instrument: Instrument,
    window_minutes: int = WINDOW_MINUTES,
) -> list[SpoofingSignal]:
    """
    Runs the detector over overlapping sliding windows per account.

    Windows are `window_minutes` long and start every
    window_minutes / WINDOW_STEP_FRACTION, so a pattern that straddles one
    window boundary is still seen whole by a neighbouring window. Overlapping
    windows that fire for the same account are one episode: only the
    highest-scoring signal of each run of overlapping firing windows is kept.

    Cost: one two-pointer sweep per account — every order event enters and
    leaves the window once while _WindowState keeps the cancel/size totals.
    The full detector (market impact, explanation) only runs on windows that
    already meet the cancel-ratio and order-size thresholds.
    """
    if not all_orders:
        return []

    all_orders = sorted(all_orders, key=lambda o: o.timestamp)
    length = timedelta(minutes=window_minutes)
    step = length / WINDOW_STEP_FRACTION
    baseline_size = instrument.avg_order_size_30d or 1.0
    min_qty = MIN_SIZE_MULTIPLE * baseline_size

    # Read each ORM attribute once; everything below works on plain tuples.
    by_account: dict[str, list] = {}
    full_tape = []
    for o in all_orders:
        ts, status, price, qty = o.timestamp, o.status, o.price, o.quantity
        by_account.setdefault(o.account_id, ([], []))
        events, rows = by_account[o.account_id]
        events.append((ts, o.exchange_order_id, status == OrderStatus.CANCELLED, price * qty, qty))
        rows.append(o)
        if status == OrderStatus.EXECUTED and price and price > 0:
            full_tape.append((ts, price, o.account_id))

    signals = []
    for account_id, (events, rows) in by_account.items():
        if not any(e[2] for e in events) or max(e[4] for e in events) < min_qty:
            continue  # can never pass the cancel + size checks
        prices = None  # this account's market tape, built on first candidate window
        state = _WindowState()
        lo = hi = 0
        n = len(events)
        cursor = events[0][0]
        end = events[-1][0]
        episode: Optional[SpoofingSignal] = None
        while cursor <= end:
            window_end = cursor + length
            while hi < n and events[hi][0] < window_end:
                state.add(events[hi])
                hi += 1
            while lo < hi and events[lo][0] < cursor:
                state.remove(events[lo])
                lo += 1

            signal = None
            if (hi > lo and state.placed > 0
                    and state.cancelled / state.placed >= MIN_CANCEL_RATIO - 1e-9
                    and state.max_qty() >= min_qty):
                if prices is None:
                    prices = MarketTape((t, p) for t, p, a in full_tape if a != account_id)
                signal = detect_spoofing_for_account(
                    rows[lo:hi], instrument, cursor, window_end, market_prices=prices
                )
            if signal is not None:
                if episode is not None and signal.window_start < episode.window_end:
                    if signal.score > episode.score:
                        episode = signal
                else:
                    if episode is not None:
                        signals.append(episode)
                    episode = signal
            cursor += step
        if episode is not None:
            signals.append(episode)

    return signals
