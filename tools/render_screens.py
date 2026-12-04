"""
Render the redesigned desktop screens to PNG for review (NIRIKSHAK_UI_REDESIGN.md, "Part 1 … screenshots").

    python -m tools.render_screens --part 1 [--out docs/screens/part1]

Everything runs offscreen against a THROW-AWAY database seeded with demo data: SYNTHETIC alerts (source
synthetic_demo, labelled SAMPLE DATA in the app) on real NSE symbols, a few synthetic verdicts and scan runs.
Price charts read the backfilled public market data READ-ONLY (NIRIKSHAK_DATA_DIR); the few residual days the
peer comparison needs are COPIED into a temporary AI folder, so no replay output is touched.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = [  # symbol, pattern, severity, score, event date, explanation (SYNTHETIC demo cases)
    ("RELIANCE", "volume_spike", "high", 0.72, "2024-12-11",
     "RELIANCE on 2024-12-11: session volume was 3.2× the baseline average (24,511,203 vs avg 7,659,750). "
     "Session return +2.14% (UP). Threshold: >3.0×=medium, >10.0×=critical (unvalidated heuristic)."),
    ("SBIN", "sustained_volume", "medium", 0.58, "2024-12-12",
     "SBIN: 3+ consecutive sessions of abnormal volume (avg 2.4× baseline, threshold 2.0×). "
     "Sessions: ['2024-12-10', '2024-12-11', '2024-12-12']."),
    ("INFY", "price_anomaly", "critical", 0.86, "2024-12-13",
     "INFY on 2024-12-13: close-to-close return +6.08% is 5.9σ from its 30-session baseline (mean +0.11%, sd 1.01%). "
     "Threshold: z>4.0=medium, z>7.0=critical (unvalidated heuristic)."),
    ("YESBANK", "volume_delivery_divergence", "high", 0.64, "2024-12-10",
     "YESBANK: volume 3.6σ above its usual level versus peers while delivery % is 2.4σ below (today 21.3% vs "
     "baseline 38.9%). Much of the volume did not end in delivery."),
    ("TATAMOTORS", "momentum_reversal", "medium", 0.55, "2024-12-12",
     "TATAMOTORS on 2024-12-12: 3-session run-up +7.4% followed by reversal -3.6%. This shape resembles a "
     "pump-and-dump pattern."),
    ("AXISBANK", "price_anomaly", "low", 0.47, "2024-12-11",
     "AXISBANK on 2024-12-11: close-to-close return -4.2% is 4.1σ from its 30-session baseline."),
]


def _setup_env(tmp: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
    os.environ["DATABASE_URL"] = f"sqlite:///{tmp / 'render.db'}".replace("\\", "/")
    os.environ["NIRIKSHAK_DATA_DIR"] = str(ROOT / "var" / "nirikshak")
    os.environ["NIRIKSHAK_AI_DIR"] = str(tmp / "ai")
    os.environ["SENTINEL_TOKEN_PATH"] = str(tmp / "no_token.json")
    os.environ["SENTINEL_MODE"] = "demo"
    src = ROOT / "var" / "nirikshak" / "market" / "residuals"
    dst = tmp / "ai" / "market" / "residuals"
    for d in sorted(x for x in src.glob("date=*") if x.name <= "date=2024-12-13")[-60:]:     # copies, never moves
        shutil.copytree(d, dst / d.name)


def _demo_services() -> None:
    """SYNTHETIC rows (DEMO symbols) for the screens a fresh database leaves empty; no broker or network call."""
    from app.services import live_service, system_service, threshold_service
    from desktop.views import ai, briefing
    tick = {"n": 0}

    def quotes() -> dict:
        tick["n"] += 1
        return {"status": "ok", "quotes": [
            {"symbol": f"NSE:DEMO{i}-EQ", "ltp": 100.0 * i + (tick["n"] * (i + 2) % 5), "change_pct": 1.4 - 0.7 * i,
             "prev_close": 100.0 * i, "bid": 100.0 * i - 0.1, "ask": 100.0 * i + 0.1, "volume": 120_000 * i}
            for i in range(1, 7)]}
    live_service.watchlist = quotes
    stats = system_service.db_stats
    system_service.db_stats = lambda db: {**stats(db), "database": "render.db"}      # no user folder in the images
    day = "2024-12-13"
    briefing._brief = lambda: {
        "day": day, "generated_at": f"{day}T13:05:00", "data_quality": "ok", "decision": "rejected",
        "drift": {"regime": "normal", "calendar_key": "normal_day"},
        "reasons": ["SYNTHETIC example: challenger recall was lower than the champion's"],
        "cases": [{"symbol": f"DEMO{i}", "case_priority": 0.95 - 0.04 * i, "anomaly_score": 0.99 - 0.02 * i,
                   "anomaly_z": 6.2 - 0.3 * i, "detectors": ["volume_delivery_divergence"] if i % 3 == 1 else [],
                   "top_features": ["log volume", "delivery pct"], "priority_breakdown": {}} for i in range(1, 21)]}
    briefing._lab = lambda: {
        "kb_versions": 30, "shadow": {"checks": 0, "with_l1_baseline": 0, "both_fired": 0, "only_fixed_fired": 0,
                                      "only_l1_fired": 0, "note": "SYNTHETIC example."},
        "days": [{"day": f"2024-11-{i:02d}", "decision": "promoted" if i % 9 == 0 else "rejected", "cases_today": 20,
                  "recall_champion": 0.70 + (i % 4) * 0.02, "recall_challenger": 0.68 + (i % 5) * 0.025,
                  "false_alert_champion": 0.05 + (i % 3) * 0.01, "false_alert_challenger": 0.06 + (i % 4) * 0.008,
                  "reasons": []} for i in range(1, 31)]}
    ai._emerging_rows = lambda: [
        {"id": i, "status": "candidate", "name": "", "weeks": 2 + i, "members": 5 + i, "first_week": "2024-W46",
         "profile": {"log_volume_pz": 3.4 - i, "log_return_pz": 1.1, "delivery_pct_pz": -2.6, "range_pz": 0.8 * i},
         "recent_members": [[day, f"DEMO{i}{k}"] for k in range(5)]} for i in (1, 2)]
    threshold_service.pending_rows = lambda db: [
        {"version": 10 + i, "threshold_name": n, "segment": "mid|equity", "old": 3.0, "new": 3.3, "direction": "raise",
         "reviewed_alerts": 24, "confirmed": 2, "false_positive": 22, "near_miss_confirmed": 0,
         "precision_upper_90": 0.21, "reason": "SYNTHETIC example: most reviewed alerts were false positives."}
        for i, n in enumerate(("volume_spike_medium_x", "price_anomaly_medium_z"))]
    threshold_service.sample_rows = lambda db, n=20, seed=None: [
        {"id": i, "symbol": f"DEMO{i}", "pattern_type": "volume_spike", "threshold_name": "volume_spike_medium_x",
         "value": 3 * f, "threshold_value": 3.0, "share_of_threshold": f, "segment": "mid|equity", "event_date": day,
         "source": "synthetic_demo"} for i, f in enumerate((0.71, 0.78, 0.84, 0.9, 0.97), 1)]


def _seed() -> None:
    import app.security.access_log  # noqa: F401
    from app.alerts.manager import create_or_update_alert
    from app.db.models import Instrument, InstrumentType, ScanRun
    from app.db.session import SessionLocal, init_db
    from app.services import verdict_service
    init_db()
    db = SessionLocal()
    ids = []
    for sym, pat, sev, score, day, expl in DEMO:
        inst = Instrument(id=str(uuid.uuid4()), symbol=sym, exchange="NSE", instrument_type=InstrumentType.EQUITY,
                          source="synthetic_demo", avg_daily_volume_30d=8e6)
        db.add(inst); db.commit()
        d = date.fromisoformat(day)
        st = datetime(d.year, d.month, d.day, 3, 45)
        a, _ = create_or_update_alert(db, inst, pat, score, sev, [], st, st + timedelta(hours=6), expl, event_date=d,
                                      source="synthetic_demo")
        ids.append(a.id)
    # a few synthetic verdicts on extra demo alerts, so "AI learning" shows progress (labelled demo in the app)
    for k in range(9):
        inst = Instrument(id=str(uuid.uuid4()), symbol=f"DEMOV{k}", exchange="NSE", source="synthetic_demo",
                          instrument_type=InstrumentType.EQUITY)
        db.add(inst); db.commit()
        st = datetime(2024, 11, 4 + k, 3, 45)
        a, _ = create_or_update_alert(db, inst, "volume_spike" if k < 6 else "price_anomaly", 0.6, "high", [], st,
                                      st + timedelta(hours=6), "synthetic demo case", event_date=st.date(),
                                      source="synthetic_demo")
        verdict_service.record_verdict(db, a.id, "false_positive" if k % 3 else "confirmed_manipulation",
                                       "analyst", "demo reviewer", notes="synthetic demo verdict")
    now = datetime.utcnow()
    for k in range(20):
        t = now - timedelta(minutes=5 * (20 - k))
        db.add(ScanRun(started_at=t, finished_at=t + timedelta(seconds=38 + k % 5), mode="live", status="ok",
                       symbols_scanned=15, symbols_failed=0, detections=(k * 7) % 5, alerts_created=1 if k % 3 == 0 else 0,
                       alerts_updated=1))
    db.commit()
    db.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", type=int, default=1)
    ap.add_argument("--out", default=None, help="default docs/screens/part<N>")
    a = ap.parse_args(argv)
    out = Path(a.out or ROOT / "docs" / "screens" / f"part{a.part}").resolve()
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="nirikshak_render_"))
    _setup_env(tmp)
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import QThreadPool
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from desktop import theme
    theme.apply(app)
    _seed()
    if a.part == 2:
        _demo_services()
    import desktop.main_window as mw
    from desktop.settings import Settings
    status = {"mode": "demo", "db_path": "render.db (throw-away demo database)", "open_alerts": 6,
              "critical_open": 1, "review_pending": 6,
              "last_scan": {"started_at": (datetime.utcnow() - timedelta(minutes=4)).isoformat(),
                            "finished_at": (datetime.utcnow() - timedelta(minutes=3, seconds=21)).isoformat(),
                            "mode": "live", "status": "ok"},
              "scheduler": {"running": True, "state": "active", "other_process": False,
                            "message": "Scheduler running · scan lease held by this app"},
              "fyers": {"token_valid": True, "token_date": None, "error": None}}
    w = mw.MainWindow(Settings(mode="demo", reviewer_name="demo reviewer", reduce_motion=True), status_fn=lambda: status)

    def settle(n=60):
        for _ in range(n):
            app.processEvents()
            QThreadPool.globalInstance().waitForDone(40)

    from desktop.views import VIEWS
    part1 = ("home", "alerts", "review")
    keys = part1 if a.part == 1 else [k for k, *_ in VIEWS if k not in part1]
    shots = []
    for width, height in ((1920, 1080), (1366, 768)):
        w.resize(width, height)
        w.show()
        settle(30)
        for key in keys:
            if key == "review":
                w.views["review"]._list_auto = True      # re-apply "case list collapsed below 1500 px" per size
            w.go_to(key)
            settle(80)
            if key == "alerts":
                v = w.views["alerts"]
                row = next((r for r in range(v.proxy.rowCount()) if v.proxy.source_row(r)["instrument_symbol"] == "INFY"), 0)
                v.table.selectRow(row)
                settle(120)
            if key == "review":
                settle(120)
            if key == "watchlist":                      # a few refreshes, so the session sparkline has points
                for _ in range(8):
                    w.views[key].refresh_quotes()
                    settle(4)
            if key == "instruments":
                w.views[key].table.selectRow(0)
                settle(120)
            if key == "normality":
                w.views[key].symbol.setText("SBIN")
                w.views[key].refresh()
                settle(120)
            name = out / f"{key}_{width}x{height}.png"
            w.grab().save(str(name))
            shots.append(name)
        if a.part == 1 and width == 1920:
            w.go_to("home")
            settle(40)
            w.open_palette()
            w.command_palette.input.setText("run")
            settle(20)
            pal = out / f"command_palette_{width}x{height}.png"
            w.grab().save(str(pal))
            w.command_palette.close()
            w.sidebar.set_collapsed(True)
            w.go_to("alerts")
            settle(60)
            col = out / f"sidebar_collapsed_{width}x{height}.png"
            w.grab().save(str(col))
            w.sidebar.set_collapsed(False)
            shots += [pal, col]
    for s in shots:
        print("saved", s.relative_to(ROOT))
    QThreadPool.globalInstance().waitForDone(5000)
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
