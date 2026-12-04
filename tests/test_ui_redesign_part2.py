"""UI redesign Part 2 (NIRIKSHAK_UI_REDESIGN.md §8): shared cell kinds and the restyled screens' behaviour."""
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")


class Ctx:
    """Runs tasks inline; records navigation."""
    SCAN_LIMIT = 15

    def __init__(self):
        self.visited = []

    def run_task(self, fn, on_result=None):
        pass

    def go_to(self, key):
        self.visited.append(key)

    def open_fyers_login(self):
        pass

    def scan_now(self):
        pass


def test_desktop_never_imports_numpy():
    root = Path(__file__).resolve().parent.parent / "desktop"
    assert [p.name for p in root.rglob("*.py") if "import numpy" in p.read_text(encoding="utf-8")] == []


@pytest.mark.parametrize("text, token", [
    ("ok", "mkt.up"), ("live (Fyers)", "mkt.up"), ("end of day (public NSE files)", "mkt.up"),
    ("degraded", "warn.amber"), ("not integrated", "text.muted"), ("not connected", "text.muted"),
    ("inactive", "text.muted"), ("UNTESTABLE", "text.muted"), ("synthetic only", "text.muted"),
    ("no data yet", "text.muted"), ("not yet trained (3/30, ≥ 8 each)", "text.muted"), ("failed", "sev.critical")])
def test_status_dot_colours(text, token):
    from desktop.widgets.common import status_token
    assert status_token(text) == token


def test_watchlist_flashes_a_changed_ltp_and_builds_the_session_sparkline(qtbot):
    from desktop.models.table_model import FLASH_ROLE
    from desktop.views.watchlist import WatchlistView
    v = WatchlistView(Ctx())
    qtbot.addWidget(v)

    def quote(ltp):
        v._quotes({"status": "ok", "quotes": [{"symbol": "NSE:SBIN-EQ", "ltp": ltp, "change_pct": 1.0}]})

    def flash():
        return v.quotes_model.data(v.quotes_model.index(0, 1), FLASH_ROLE)
    quote(100.0)
    assert flash() is None                       # nothing to compare with yet
    quote(101.0)
    assert flash() == "up"
    qtbot.waitUntil(lambda: flash() is None, timeout=2000)
    quote(99.0)
    assert flash() == "down" and v.quotes_model.row(0)["intraday"] == [100.0, 101.0, 99.0]


def test_proposal_cards_approve_their_own_proposal(qtbot):
    from desktop.views.ai import ThresholdProposalsView
    v = ThresholdProposalsView(Ctx())
    qtbot.addWidget(v)
    base = {"segment": "mid|equity", "old": 3.0, "new": 3.3, "direction": "raise", "reviewed_alerts": 24,
            "confirmed": 2, "false_positive": 22, "near_miss_confirmed": 0, "precision_upper_90": 0.2, "reason": "r"}
    v._show([{**base, "version": 7, "threshold_name": "a"}, {**base, "version": 8, "threshold_name": "b"}])
    asked = []
    v.confirm = lambda title, text: asked.append(text) and False
    v.cards.lay.itemAt(1).widget().approve_btn.click()
    v.cards.lay.itemAt(0).widget().reject_btn.click()
    assert asked[0].startswith("Change b ") and "proposal for a " in asked[1]
    v._show([])
    v.empty.button.click()
    assert v.ctx.visited == ["review"] and v.cards.lay.count() == 0


def test_cluster_cards_promote_needs_a_name(qtbot):
    from desktop.views.ai import EmergingPatternsView
    v = EmergingPatternsView(Ctx())
    qtbot.addWidget(v)
    v._show([{"id": 4, "status": "candidate", "name": "", "weeks": 3, "members": 6, "first_week": "2026-W44",
              "profile": {"log_volume_pz": 3.1, "basis_pz": None}, "recent_members": [["2026-11-27", "DEMO1"]]}])
    c = v.cards.lay.itemAt(0).widget()
    asked = []
    v.confirm = lambda title, text: asked.append(text) and False
    c.promote_btn.click()
    assert asked == [] and c.profile.values == [("log volume", 3.1)] and "DEMO1" in c.members.text()
    c.name.setText("quiet accumulation")
    c.promote_btn.click()
    assert "cluster 4 as 'quiet accumulation'" in asked[0]


def test_every_cell_kind_paints(qtbot):
    from desktop.widgets.common import make_table
    kinds = ("pct", "spark", "share", "z", "status", "timeline", "severity")
    view, model, _ = make_table([(k, k, k) for k in kinds])
    qtbot.addWidget(view)
    model.set_rows([{"pct": -1.2, "spark": [1, 2, 1], "share": 0.9, "z": -2.5, "status": "ok", "timeline": 3,
                     "severity": "high"}, {k: None for k in kinds}])
    view.resize(900, 200)
    view.show()
    with qtbot.captureExceptions() as errors:
        view.grab()
    assert errors == []
    assert [model.data(model.index(0, c)) for c in range(7)] == ["-1.20%", "", "90%", "-2.50", "ok", "v3", "HIGH"]


def test_price_chart_draws_its_baseline_band(qtbot):
    from desktop.widgets.components import EvidenceChart
    c = EvidenceChart()
    qtbot.addWidget(c)
    rows = [{"date": f"2026-11-{i:02d}", "close": 100.0 + i % 4, "volume": 10.0} for i in range(1, 21)]

    def band_height():
        import pyqtgraph as pg
        fills = [i for i in c.price.items if isinstance(i, pg.FillBetweenItem)]
        return fills[0].path().boundingRect().height() if fills else 0
    c.set_series(rows, None)
    assert band_height() > 0
    c.set_series(rows, None, learned=([None] + [98.0] * 19, [None] + [106.0] * 19, [None] * 20))
    assert band_height() == pytest.approx(8.0)
    c.set_series(rows, None, learned=([None] * 20, [None] * 20, [None] * 20))      # baseline not ready: no band
    assert band_height() == 0


def test_page_fade_always_finishes(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from desktop import theme
    from desktop.widgets.components import fade_in
    monkeypatch.setattr(theme, "reduce_motion", False)
    w = QWidget()
    qtbot.addWidget(w)
    w.show()
    fade_in(w)
    fade_in(w)                                   # switching again before the first fade ended
    qtbot.waitUntil(lambda: w.graphicsEffect() is None, timeout=2000)


def test_pattern_column_grows_but_never_shrinks_below_its_text(qtbot):
    from desktop.widgets.common import make_table
    view, model, _ = make_table([("a", "A", "text"), ("pattern_type", "Pattern", "text"), ("b", "B", "text")])
    qtbot.addWidget(view)
    view.resize(900, 200)
    view.show()
    model.set_rows([{"a": "x" * 20, "pattern_type": "volume_delivery_divergence", "b": "y" * 20}])
    natural = view.stretch[1]
    assert view.horizontalHeader().length() == view.viewport().width() and view.columnWidth(1) > natural
    view.resize(200, 200)
    assert view.columnWidth(1) == natural


def test_a_table_that_fits_has_no_horizontal_overflow(qtbot):
    from desktop.widgets.common import make_table
    view, model, _ = make_table([("a", "A", "text"), ("b", "B", "status")])
    qtbot.addWidget(view)
    view.resize(900, 200)
    view.show()
    for _ in range(3):                           # refreshes must not widen it step by step
        model.set_rows([{"a": "x", "b": "ok"}])
    assert view.horizontalHeader().length() <= view.viewport().width()
