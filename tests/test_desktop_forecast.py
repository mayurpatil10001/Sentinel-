"""Risk Forecast screen (NIRIKSHAK_JKL_SPEC L5)."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QGraphicsSimpleTextItem, QLabel  # noqa: E402

from app.nirikshak_ai.forecast import DISCLAIMER  # noqa: E402
from desktop.views.forecast import ForecastView, _Cell  # noqa: E402

RECORD = {"days": 4, "positives": 2, "precision_at_50": 0.02, "curve": []}
ROWS = [{"symbol": s, "sector": sec, "size": size, "risk_30d": r, "risk_90d": r, "weak_30d": None, "drivers": "low turnover"}
        for s, sec, size, r in (("AAA", "Textiles", "Small", 0.6), ("BBB", "Textiles", "Small", 0.4), ("CCC", "Power", "Large", 0.1))]


def test_screen_shows_the_label_counts_disclaimer_and_heatmap(qtbot):
    v = ForecastView(None)
    qtbot.addWidget(v)
    label = "Rule-based risk index — model not yet trained (2/30 resolved)"
    v._loaded({"day": "2026-12-03", "rows": ROWS, "label": label, "record": {30: RECORD, 90: {**RECORD, "days": 0, "precision_at_50": None}}})
    text = "\n".join(x.text() for x in v.findChildren(QLabel))
    assert DISCLAIMER == "Forecast of elevated risk based on public data. Not evidence of manipulation." and DISCLAIMER in text and label in text
    assert "30 days: 4 finished forecast days checked, 2 confirmed cases" in text and "90 days: 0 finished" in text
    cells = {i.key: i for i in v.scene.items() if isinstance(i, _Cell)}
    assert set(cells) == {("Textiles", "Small"), ("Power", "Large")} and "AAA 0.600: low turnover" in cells["Textiles", "Small"].toolTip()
    assert "0.500  (2)" in {i.text() for i in v.scene.items() if isinstance(i, QGraphicsSimpleTextItem)}
    v.pick(("Textiles", "Small"))
    assert v.model.rowCount() == 2
    v.everything.click()
    assert v.model.rowCount() == 3


def test_briefing_has_the_forecast_disclaimer():
    from pathlib import Path
    import desktop.views.briefing as b
    assert "Banner(FORECAST_DISCLAIMER" in Path(b.__file__).read_text(encoding="utf-8")
