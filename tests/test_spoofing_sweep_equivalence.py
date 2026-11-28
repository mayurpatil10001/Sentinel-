"""
tests/test_spoofing_sweep_equivalence.py
========================================
The two-pointer sweep in run_spoofing_detection must give exactly the same
signals as the straightforward version it replaced (slice every window,
run the full detector on each).
"""
import random
import uuid
from bisect import bisect_left
from datetime import datetime, timedelta

import pytest

from app.db.models import Instrument, InstrumentType, Order, OrderSide, OrderStatus
from app.detection.spoofing import (
    WINDOW_STEP_FRACTION, detect_spoofing_for_account, market_prices_from_orders,
    run_spoofing_detection,
)


def reference(all_orders, instrument, window_minutes=15):
    """The pre-sweep algorithm: every window sliced and fully evaluated."""
    all_orders = sorted(all_orders, key=lambda o: o.timestamp)
    by_account = {}
    for o in all_orders:
        by_account.setdefault(o.account_id, []).append(o)
    length = timedelta(minutes=window_minutes)
    step = length / WINDOW_STEP_FRACTION
    signals = []
    for account_id, orders in by_account.items():
        prices = market_prices_from_orders(all_orders, exclude_account=account_id)
        times = [o.timestamp for o in orders]
        cursor, end, episode = times[0], times[-1], None
        while cursor <= end:
            w_end = cursor + length
            window = orders[bisect_left(times, cursor):bisect_left(times, w_end)]
            sig = detect_spoofing_for_account(window, instrument, cursor, w_end, market_prices=prices) if window else None
            if sig is not None:
                if episode is not None and sig.window_start < episode.window_end:
                    if sig.score > episode.score:
                        episode = sig
                else:
                    if episode is not None:
                        signals.append(episode)
                    episode = sig
            cursor += step
        if episode is not None:
            signals.append(episode)
    return signals


def _key(signals):
    return sorted((s.account_id, s.window_start, round(s.score, 9), s.price_impact_pct is None,
                   tuple(sorted(s.order_ids))) for s in signals)


def _dataset(seed: int):
    rng = random.Random(seed)
    inst = Instrument(id="i", symbol="X", exchange="NSE", instrument_type=InstrumentType.EQUITY,
                      avg_order_size_30d=500)
    t0 = datetime(2026, 11, 20, 4, 0)
    orders = []
    accounts = [f"A{i}" for i in range(8)]
    for _ in range(rng.randint(50, 400)):
        acct = rng.choice(accounts)
        eoid = uuid.UUID(int=rng.getrandbits(128)).hex[:12]
        ts = t0 + timedelta(seconds=rng.randint(0, 3 * 3600))
        qty = rng.choice([100, 300, 500, 2000, 4000])
        side = rng.choice([OrderSide.BUY, OrderSide.SELL])
        px = round(100 + rng.uniform(-2, 2), 2)
        # most orders: placed then (maybe) cancelled/executed later
        orders.append(Order(id=str(uuid.uuid4()), exchange_order_id=eoid, account_id=acct, instrument_id="i",
                            side=side, status=OrderStatus.PLACED, price=px, quantity=qty, filled_quantity=0,
                            timestamp=ts, exchange="NSE"))
        final = rng.choices([OrderStatus.CANCELLED, OrderStatus.EXECUTED, None], [0.6, 0.3, 0.1])[0]
        if final is not None:
            later = ts + timedelta(seconds=rng.randint(1, 1500))
            orders.append(Order(id=str(uuid.uuid4()), exchange_order_id=eoid, account_id=acct, instrument_id="i",
                                side=side, status=final, price=round(px + rng.uniform(-1, 1), 2), quantity=qty,
                                filled_quantity=qty if final == OrderStatus.EXECUTED else 0,
                                timestamp=later, exchange="NSE"))
    return orders, inst


@pytest.mark.parametrize("seed", range(40))
def test_sweep_matches_reference(seed):
    orders, inst = _dataset(seed)
    assert _key(run_spoofing_detection(orders, inst)) == _key(reference(orders, inst))


@pytest.mark.parametrize("seed", range(10))
def test_sweep_matches_reference_on_demo_spoof(seed):
    from demo.generate_synthetic_orderflow import generate_demo_dataset

    random.seed(seed)
    inst, orders = generate_demo_dataset()
    got = run_spoofing_detection(orders, inst)
    assert got and _key(got) == _key(reference(orders, inst))


def test_random_datasets_do_produce_signals():
    """Guard against a vacuous equivalence test: some seeds must fire."""
    fired = sum(bool(run_spoofing_detection(*_dataset(seed))) for seed in range(40))
    assert fired >= 5
