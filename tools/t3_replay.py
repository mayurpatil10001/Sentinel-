"""
T3 replay harness (architecture Phase I): stream SYNTHETIC order flow through the EventBus into the
order-level detectors (spoofing, coordinated pump, circular trading) at increasing target rates and measure
throughput and per-window detection latency on this machine. Everything here is synthetic: it measures the
code path, not detection quality on real exchange data (which the laptop doesn't have).

    python -m tools.t3_replay                       # print the table
    python -m tools.t3_replay --write               # also write docs/SCALE_TEST.md

Events are generated before timing starts; the publisher paces itself to the target rate (None = as fast as
possible). Each instrument's 30-minute window closes with a `window_close` event; its detectors run then, and
the window latency is the time from that event to the end of detection (the in-process bus is synchronous,
so detection time also caps throughput).
"""
from __future__ import annotations

import argparse
import os
import platform as pyplatform
import random
import statistics
import sys
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from app.db.models import Order, OrderSide, OrderStatus, Trade
from app.detection.circular_trading import detect_circular_trading
from app.detection.coordinated_pump import detect_coordinated_pump
from app.detection.spoofing import detect_spoofing_for_account, market_prices_from_orders
from app.platform.adapters.laptop.runtime import InProcessEventBus
from demo.generate_synthetic_orderflow import generate_normal_noise, inject_spoofing_pattern, make_instrument

WINDOW = timedelta(minutes=30)
ROOT = Path(__file__).resolve().parents[1]


class _Acct:
    def __init__(self, account_id):
        self.account_id = account_id


def _order(inst, acct, side, qty, price, t, status=OrderStatus.EXECUTED) -> Order:
    return Order(id=str(uuid.uuid4()), exchange_order_id=str(uuid.uuid4())[:12], account_id=acct,
                 instrument_id=inst.id, side=side, status=status, price=price, quantity=qty,
                 filled_quantity=qty if status == OrderStatus.EXECUTED else 0, session="normal", timestamp=t,
                 exchange=inst.exchange)


def _ring(inst, start, k=3, qty=4000) -> list:
    accts = [f"RING{i}" for i in range(k)]
    out = []
    for i in range(k):
        t = Trade(id=str(uuid.uuid4()), instrument_id=inst.id, price=42.0, quantity=qty,
                  timestamp=start + timedelta(minutes=2 * i), exchange=inst.exchange,
                  buy_order_id=str(uuid.uuid4()), sell_order_id=str(uuid.uuid4()))
        t.buy_order, t.sell_order = _Acct(accts[(i + 1) % k]), _Acct(accts[i])
        out.append(t)
    return out


def generate(n_instruments: int, n_windows: int, seed: int = 7) -> list:
    """Events in time order: ("order"|"trade", instrument index, object) and ("close", index, window)."""
    random.seed(seed)
    insts = []
    for i in range(n_instruments):
        inst = make_instrument(symbol=f"SYN{i:03d}")
        inst.id = str(uuid.uuid4())
        insts.append(inst)
    events, injected = [], defaultdict(int)
    t0 = datetime(2026, 1, 5, 9, 15)
    for w in range(n_windows):
        start = t0 + w * WINDOW
        for i, inst in enumerate(insts):
            evs = [("order", i, o) for o in generate_normal_noise(inst, start, n_accounts=10, n_orders_each=4)]
            kind = (w * n_instruments + i) % 10
            if kind == 0:
                evs += [("order", i, o) for o in inject_spoofing_pattern(inst, start + timedelta(minutes=5))]
                injected["spoofing"] += 1
            elif kind == 3:
                evs += [("order", i, _order(inst, f"PUMP{a}", OrderSide.BUY, 6000, 43.0, start + timedelta(minutes=a)))
                        for a in range(5)]
                injected["coordinated_pump"] += 1
            elif kind == 6:
                evs += [("trade", i, t) for t in _ring(inst, start + timedelta(minutes=3))]
                injected["circular_trading"] += 1
            evs.sort(key=lambda e: e[2].timestamp)
            events += evs + [("close", i, (start, start + WINDOW))]
    return insts, events, dict(injected)


class Pipeline:
    def __init__(self, bus, insts):
        self.insts = insts
        self.orders, self.trades = defaultdict(list), defaultdict(list)
        self.latency, self.found = [], defaultdict(int)
        bus.subscribe("t3.order", lambda e: self.orders[e["i"]].append(e["obj"]))
        bus.subscribe("t3.trade", lambda e: self.trades[e["i"]].append(e["obj"]))
        bus.subscribe("t3.close", self.close)

    def close(self, e) -> None:
        t = time.perf_counter()
        i, (ws, we) = e["i"], e["window"]
        inst, orders, trades = self.insts[i], self.orders.pop(i, []), self.trades.pop(i, [])
        market = market_prices_from_orders(orders)
        by_acct = defaultdict(list)
        for o in orders:
            by_acct[o.account_id].append(o)
        for acct, os_ in by_acct.items():
            if detect_spoofing_for_account(sorted(os_, key=lambda o: o.timestamp), inst, ws, we, market):
                self.found["spoofing"] += 1
        if detect_coordinated_pump([o for o in orders if o.side == OrderSide.BUY], inst, ws, we):
            self.found["coordinated_pump"] += 1
        if trades and detect_circular_trading(trades, inst, ws, we):
            self.found["circular_trading"] += 1
        self.latency.append(time.perf_counter() - t)


def run(rate, insts, events) -> dict:
    bus = InProcessEventBus()
    pipe = Pipeline(bus, insts)
    n = len(events)
    t0 = time.perf_counter()
    for k, (kind, i, obj) in enumerate(events):
        if kind == "close":
            bus.publish("t3.close", {"i": i, "window": obj})
        else:
            bus.publish(f"t3.{kind}", {"i": i, "obj": obj})
        if rate and k % 100 == 0:
            ahead = (k + 1) / rate - (time.perf_counter() - t0)
            if ahead > 0:
                time.sleep(ahead)
    dt = time.perf_counter() - t0
    lat = sorted(pipe.latency)
    pct = lambda q: lat[min(len(lat) - 1, int(q * len(lat)))] * 1000 if lat else None
    return {"target_rate": rate, "events": n, "seconds": dt, "events_per_s": n / dt, "windows": len(lat),
            "latency_ms_p50": statistics.median(lat) * 1000 if lat else None, "latency_ms_p95": pct(0.95),
            "latency_ms_max": lat[-1] * 1000 if lat else None, "found": dict(pipe.found)}


def report(results, injected, meta) -> str:
    L = ["# T3 replay — measured throughput and latency (SYNTHETIC)", "",
         "> **SYNTHETIC order flow** (`demo/generate_synthetic_orderflow.py` noise + injected spoofing, coordinated-pump "
         "and circular-trading rings), streamed through the laptop `InProcessEventBus` into the order-level detectors. "
         "These numbers measure this laptop and this code path only — not detection quality on real exchange data, "
         "which requires regulator (T3) access. Generated by `python -m tools.t3_replay --write`.", "",
         f"Measured {meta['when']} on {meta['machine']} ({meta['cpus']} logical CPUs), Python {meta['python']}. "
         f"{meta['instruments']} instruments × {meta['windows']} thirty-minute windows = {meta['events']:,} events.", "",
         "| Target rate (events/s) | Achieved (events/s) | Windows | Window latency p50 (ms) | p95 (ms) | max (ms) |",
         "|---|---|---|---|---|---|"]
    for r in results:
        tr = "as fast as possible" if not r["target_rate"] else f"{r['target_rate']:,}"
        L.append(f"| {tr} | {r['events_per_s']:,.0f} | {r['windows']} | {r['latency_ms_p50']:.2f} | "
                 f"{r['latency_ms_p95']:.2f} | {r['latency_ms_max']:.2f} |")
    L += ["", "Injected (synthetic) vs flagged per run (same in every run — detection is deterministic): "
          + ", ".join(f"{k} {results[0]['found'].get(k, 0)} flagged / {v} injected" for k, v in sorted(injected.items()))
          + ". Flags can include noise accounts; this is a code-path check, not a precision or recall measurement.",
          "", "When the achieved rate is below the target, the single-threaded in-process bus is the limit: "
          "detection runs inside `publish()`. The cluster design (docs/ARCHITECTURE_CLUSTER.md) partitions the event "
          "bus by instrument and runs detectors in parallel stream processors."]
    return "\n".join(L) + "\n"


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--instruments", type=int, default=40)
    ap.add_argument("--windows", type=int, default=6)
    ap.add_argument("--rates", default="2000,10000,50000,0", help="comma list; 0 = as fast as possible")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    insts, events, injected = generate(a.instruments, a.windows)
    results = [run(int(r) or None, insts, events) for r in a.rates.split(",")]
    meta = {"when": datetime.now().strftime("%Y-%m-%d %H:%M"), "machine": pyplatform.processor() or pyplatform.machine(),
            "cpus": os.cpu_count(), "python": pyplatform.python_version(), "instruments": a.instruments,
            "windows": a.windows, "events": len(events)}
    text = report(results, injected, meta)
    sys.stdout.write(text)
    if a.write:
        (ROOT / "docs" / "SCALE_TEST.md").write_text(text, encoding="utf-8")
    return {"results": results, "injected": injected, "meta": meta}


if __name__ == "__main__":
    main()
