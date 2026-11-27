"""
tests/test_spoofing_price_impact.py
===================================
Spoofing price impact must be the MARKET's move (other participants' trades)
toward the spoof side while the orders rested — not the spread of the
spoofing account's own limit prices. With no market prices, impact is None
and is skipped (build prompt Phase 0, item 1).
"""
import random
import uuid
from datetime import datetime, timedelta

import pytest

from app.db.models import Instrument, InstrumentType, Order, OrderSide, OrderStatus
from app.detection.spoofing import (
    MIN_PRICE_IMPACT_PCT,
    detect_spoofing_for_account,
    market_prices_from_orders,
    run_spoofing_detection,
)

T0 = datetime(2026, 11, 20, 4, 0, 0)
SPOOFER = "ACC-SPOOF"


@pytest.fixture
def instr():
    return Instrument(
        id=str(uuid.uuid4()), symbol="TESTCO", exchange="NSE",
        instrument_type=InstrumentType.PENNY_STOCK,
        avg_order_size_30d=500, avg_daily_volume_30d=100_000,
        avg_daily_turnover_30d=1_000_000,
    )


def _order(instr, eid, side, qty, price, status, dt, account=SPOOFER):
    return Order(
        id=str(uuid.uuid4()), exchange_order_id=eid, account_id=account,
        instrument_id=instr.id, side=side, status=status, price=price,
        quantity=qty, filled_quantity=qty if status == OrderStatus.EXECUTED else 0,
        timestamp=dt, exchange="NSE",
    )


def _spoof(instr, side=OrderSide.BUY, prices=(8.50, 8.55, 8.60, 8.65)):
    """Four large orders on one side, all cancelled; limit prices spread 1.8%."""
    orders = []
    for i, px in enumerate(prices):
        orders.append(_order(instr, f"EO-{i}", side, 2200, px, OrderStatus.PLACED,
                             T0 + timedelta(minutes=i)))
    for i, px in enumerate(prices):
        orders.append(_order(instr, f"EO-{i}", side, 2200, px, OrderStatus.CANCELLED,
                             T0 + timedelta(minutes=4, seconds=10 * i)))
    return orders


def _tape(instr, prices, start=T0 - timedelta(seconds=30), step=timedelta(seconds=50)):
    """Trades by other participants at the given prices."""
    return [
        _order(instr, f"MKT-{i}", OrderSide.BUY, 200, px, OrderStatus.EXECUTED,
               start + step * i, account=f"MKT{i}")
        for i, px in enumerate(prices)
    ]


def _detect(instr, account_orders, tape_orders):
    prints = market_prices_from_orders(account_orders + tape_orders, exclude_account=SPOOFER)
    return detect_spoofing_for_account(
        account_orders, instr, T0, T0 + timedelta(minutes=15), market_prices=prints,
    )


def test_flat_market_wide_own_spread_does_not_trigger_on_impact(instr):
    # Phase 0 acceptance: own limit prices spread 1.8% (8.50 -> 8.65), market flat.
    # The old detector called that spread "impact"; now impact is ~0 and it doesn't fire.
    assert _detect(instr, _spoof(instr), _tape(instr, [8.50, 8.50, 8.51, 8.50, 8.50])) is None


def test_no_market_prices_skips_impact(instr):
    # Without market prices impact is unknown: the condition and its weight are
    # skipped (not faked from the account's own prices) and the explanation says so.
    sig = detect_spoofing_for_account(_spoof(instr), instr, T0, T0 + timedelta(minutes=15))
    assert sig is not None
    assert sig.price_impact_pct is None
    assert "NOT measured" in sig.explanation
    with_impact = _detect(instr, _spoof(instr), _tape(instr, [8.00, 8.05, 8.10, 8.20, 8.30]))
    assert sig.score < with_impact.score  # no impact credit without evidence


def test_market_rising_into_buy_wall_fires(instr):
    sig = _detect(instr, _spoof(instr), _tape(instr, [8.00, 8.05, 8.10, 8.20, 8.30]))
    assert sig is not None
    assert sig.price_impact_pct == pytest.approx((8.30 - 8.00) / 8.00 * 100)
    assert "other participants" in sig.explanation


def test_market_falling_against_buy_wall_is_not_impact(instr):
    assert _detect(instr, _spoof(instr), _tape(instr, [8.30, 8.20, 8.10, 8.05, 8.00])) is None


def test_sell_wall_needs_market_to_fall(instr):
    spoof = _spoof(instr, side=OrderSide.SELL)
    falling = _detect(instr, spoof, _tape(instr, [8.30, 8.20, 8.10, 8.05, 8.00]))
    assert falling is not None
    assert falling.price_impact_pct == pytest.approx((8.30 - 8.00) / 8.30 * 100)
    assert _detect(instr, spoof, _tape(instr, [8.00, 8.05, 8.10, 8.20, 8.30])) is None


def test_spoofers_own_fills_do_not_count_as_impact(instr):
    spoof = _spoof(instr)
    # The spoofer's own trades at inflated prices, plus a flat market.
    own_fills = [
        _order(instr, f"OWN-{i}", OrderSide.BUY, 100, px, OrderStatus.EXECUTED,
               T0 + timedelta(minutes=i, seconds=30))
        for i, px in enumerate([8.40, 8.60, 8.80])
    ]
    tape = _tape(instr, [8.50, 8.50, 8.50, 8.50, 8.50])
    assert _detect(instr, spoof + own_fills, tape) is None


def test_no_reference_trade_means_impact_not_measured(instr):
    # Market trades only start after the spoof is placed: nothing to compare to.
    late = _tape(instr, [8.00, 8.40], start=T0 + timedelta(seconds=30))
    sig = _detect(instr, _spoof(instr), late)
    assert sig is not None and sig.price_impact_pct is None


def test_run_detection_ignores_spoofers_own_fills(instr):
    own_fills = [
        _order(instr, f"OWN-{i}", OrderSide.BUY, 100, px, OrderStatus.EXECUTED,
               T0 + timedelta(minutes=i, seconds=30))
        for i, px in enumerate([8.40, 8.60, 8.80])
    ]
    orders = _spoof(instr) + own_fills + _tape(instr, [8.50, 8.50, 8.50, 8.50, 8.50])
    assert run_spoofing_detection(orders, instr) == []


def test_run_spoofing_detection_uses_other_accounts_trades(instr):
    orders = _spoof(instr) + _tape(instr, [8.00, 8.05, 8.10, 8.20, 8.30])
    sigs = run_spoofing_detection(orders, instr)
    assert [s.account_id for s in sigs] == [SPOOFER]
    assert sigs[0].price_impact_pct >= MIN_PRICE_IMPACT_PCT


@pytest.mark.parametrize("seed", range(10))
def test_synthetic_generator_spoofer_detected(seed):
    from demo.generate_synthetic_orderflow import generate_demo_dataset

    random.seed(seed)
    instrument, orders = generate_demo_dataset()
    sigs = run_spoofing_detection(orders, instrument)
    assert {s.account_id for s in sigs} == {"ACC9999"}


def test_no_market_data_severity_is_capped_below_critical(instr):
    # Strongest possible no-impact case: full cancellation, 10x size, opposite-side fill.
    orders = []
    for i in range(4):
        orders.append(_order(instr, f"BIG-{i}", OrderSide.BUY, 50_000, 8.50, OrderStatus.PLACED,
                             T0 + timedelta(minutes=i)))
        orders.append(_order(instr, f"BIG-{i}", OrderSide.BUY, 50_000, 8.50, OrderStatus.CANCELLED,
                             T0 + timedelta(minutes=4, seconds=10 * i)))
    orders.append(_order(instr, "SELL-1", OrderSide.SELL, 10, 8.60, OrderStatus.EXECUTED,
                         T0 + timedelta(minutes=6)))
    sig = detect_spoofing_for_account(orders, instr, T0, T0 + timedelta(minutes=15))
    assert sig is not None and sig.price_impact_pct is None
    assert sig.score <= 0.80 + 1e-9
    assert sig.severity != "critical"
    assert "Severity capped: no market price data" in sig.explanation
