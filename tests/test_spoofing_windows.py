"""
tests/test_spoofing_windows.py
==============================
run_spoofing_detection uses overlapping sliding windows, keeps one signal per
episode, and reports one order id per distinct order.
"""
import uuid
from datetime import datetime, timedelta

import pytest

from app.db.models import Instrument, InstrumentType, Order, OrderSide, OrderStatus
from app.detection.spoofing import run_spoofing_detection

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


def _episode(instr, start, tag):
    """Four 2200-lot BUY orders placed one a minute, all cancelled ~4 min later,
    while another participant's trades rise 8.00 -> 8.30 (+3.75%)."""
    out = []
    for i in range(4):
        out.append(_order(instr, f"{tag}-{i}", OrderSide.BUY, 2200, 8.10, OrderStatus.PLACED,
                          start + timedelta(minutes=i)))
        out.append(_order(instr, f"{tag}-{i}", OrderSide.BUY, 2200, 8.10, OrderStatus.CANCELLED,
                          start + timedelta(minutes=4, seconds=10 * i)))
    for i, px in enumerate([8.00, 8.10, 8.20, 8.30]):
        out.append(_order(instr, f"{tag}-M{i}", OrderSide.BUY, 200, px, OrderStatus.EXECUTED,
                          start - timedelta(seconds=30) + timedelta(seconds=70 * i),
                          account="MKT"))
    return out


def test_pattern_straddling_a_fixed_boundary_is_detected(instr):
    # The account's first event is at T0, so fixed 15-min windows would split
    # at T0+15 — right through an episode that runs T0+12 .. T0+16:40.
    first = _order(instr, "early", OrderSide.BUY, 10, 8.00, OrderStatus.EXECUTED, T0)
    orders = [first] + _episode(instr, T0 + timedelta(minutes=12), "A")
    sigs = run_spoofing_detection(orders, instr)
    assert [s.account_id for s in sigs] == [SPOOFER]


def test_overlapping_windows_give_one_signal_per_episode(instr):
    sigs = run_spoofing_detection(_episode(instr, T0, "A"), instr)
    assert len(sigs) == 1


def test_separate_episodes_give_separate_signals(instr):
    orders = _episode(instr, T0, "A") + _episode(instr, T0 + timedelta(hours=1), "B")
    sigs = run_spoofing_detection(orders, instr)
    assert len(sigs) == 2
    assert sigs[0].window_end <= sigs[1].window_start


def test_order_ids_are_one_per_order(instr):
    sig = run_spoofing_detection(_episode(instr, T0, "A"), instr)[0]
    # 4 orders, each with a PLACED and a CANCELLED event row.
    assert len(sig.order_ids) == 4
    assert len(set(sig.order_ids)) == 4
