"""
tests/test_desktop_honesty.py
=============================
Honesty rules for the native desktop app — the same rules
test_phase6_frontend_honesty.py and test_phase7_frontend_e13_e14.py applied to
the retired HTML dashboard, applied to every user-visible string in desktop/:
all string literals in desktop/**/*.py except docstrings (f-string text included), plus the
.qss stylesheet. Static checks: no Qt needed, so they run everywhere.

Rules ported:
  phase6  no hardcoded latency / ingest-rate / FP-rate numbers; no broker
          client ID; no "SEBI CASE INFORMED" / "EMPIRICALLY TESTED"; no claim
          of live order-book layering or circular-trade-loop detection;
          auto-refresh, scan-runs read and SAMPLE DATA labelling present.
  phase7  no "National" / "Institutional" / "Integrity Terminal" title or
          label; an honest title; no PFUTP clause text (only the SAR export,
          which renders backend text, carries it); a regulatory note; no
          "ML Confidence"; Rule Score labels; "—" for the ML column; the
          ML column reads ml_anomaly_score and the rule score reads score.
  2a/2b   claims dropped from the HTML stay dropped (SHA-256 / cryptographic
          / Indian Evidence Act, hardcoded test counts, "6 of 6", harm money).
"""
import ast
import re
from pathlib import Path

import pytest

DESKTOP = Path(__file__).resolve().parent.parent / "desktop"


def _strings(path: Path) -> list[str]:
    """String literals a user can see: everything except docstrings."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings]


@pytest.fixture(scope="module")
def ui_text() -> str:
    """Every string literal under desktop/ + the stylesheet, as one blob."""
    parts = []
    for py in sorted(DESKTOP.rglob("*.py")):
        parts += _strings(py)
    for qss in DESKTOP.rglob("*.qss"):
        parts.append(qss.read_text(encoding="utf-8"))
    assert parts, "no desktop sources found"
    return "\n".join(parts)


@pytest.fixture(scope="module")
def source() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(DESKTOP.rglob("*.py")))


# ── phase6: no fabricated numbers or claims ──────────────────────────────────

@pytest.mark.parametrize("fabricated", [
    "0.38 ms", "48,250 msgs/s", "0.0% (90-DAY EMPIRICAL)", "FALSE POSITIVE RATE:", "FAA25578",
    "SEBI CASE INFORMED", "EMPIRICALLY TESTED", "Live detected order book layering",
    "circular trade loops",
])
def test_no_fabricated_values(ui_text, fabricated):
    assert fabricated.lower() not in ui_text.lower()


def test_no_hardcoded_latency_or_throughput_numbers(ui_text):
    assert not re.search(r"\d+(\.\d+)?\s*(ms|msgs/s|ticks/s)\b", ui_text)


def test_auto_refresh_present(source):
    # HTML used setInterval; the desktop refreshes status on a QTimer.
    assert "QTimer" in source and "STATUS_REFRESH_MS" in source


def test_scan_runs_and_alerts_come_from_services(source):
    assert "scan_service.scan_runs" in source and "alerts_service.list_alerts" in source


def test_sample_data_is_labelled(ui_text, source):
    assert "SAMPLE DATA" in ui_text
    assert "is_sample_data" in source


# ── phase7 / E14: no authority claims in titles ──────────────────────────────

@pytest.mark.parametrize("claim", ["National Surveillance Terminal", "Integrity Terminal",
                                   "Institutional Market Surveillance", "national terminal"])
def test_no_authority_claims(ui_text, claim):
    assert claim.lower() not in ui_text.lower()


def test_window_title_is_honest():
    from_ = (DESKTOP / "main_window.py").read_text(encoding="utf-8")
    title = re.search(r'setWindowTitle\("([^"]+)"\)', from_).group(1)
    assert not re.search(r"national|institutional|terminal", title, re.I)
    assert any(k in title for k in ("Anomaly", "NIRIKSHAK", "Surveillance", "Market"))


# ── phase7 / E13: PFUTP clause text only in the SAR export ───────────────────

CLAUSE = re.compile(r"4\(2\)|\bReg(?:ulation)?\.?\s*[34]\b", re.I)


def test_no_pfutp_clause_text_anywhere_in_desktop(ui_text):
    # The SAR dialog shows backend-rendered SAR text; no clause is hardcoded here.
    assert not CLAUSE.search(ui_text), CLAUSE.search(ui_text)


def test_no_alleged_violation_header(ui_text):
    assert "Alleged PFUTP Regulatory Violation" not in ui_text


def test_regulatory_note_present(ui_text):
    assert "not a finding of manipulation" in ui_text
    assert "PFUTP regulation references appear only in the draft SAR export" in ui_text


# ── phase7 / E12: Rule Score, never ML confidence ────────────────────────────

def test_no_ml_confidence(ui_text):
    assert "ML Confidence" not in ui_text
    assert not re.search(r"confidence", ui_text, re.I), "no 'confidence' wording about scores"


def test_rule_score_labels_present(ui_text):
    assert "Rule Score" in ui_text


def test_ml_column_dash_and_rule_only(ui_text, source):
    assert "rule only — no ML model" in ui_text
    assert '"ML score"' in source and "ml_anomaly_score" in source
    assert "'—' if ml is None" in source or "\"—\" if ml is None" in source


def test_no_probability_wording_for_scores(ui_text):
    assert "similar to previously flagged manipulation patterns" not in ui_text
    assert "not a manipulation probability" in ui_text


# ── 2a / 2b: dropped fabrications stay dropped ───────────────────────────────

@pytest.mark.parametrize("fabricated", [
    "SHA-256", "ryptographic", "Indian Evidence Act", "273 / 273", "0% Thread", "Zero Leakage",
    "6 of 6", "100% Honest", "Zero False", "Officer SO-", "Quantified Retail Harm",
    "parquet cache", "Tamper-Sealed",
])
def test_dropped_fabrications(ui_text, fabricated):
    assert fabricated not in ui_text


def test_no_hardcoded_rupee_crore_figures(ui_text):
    assert not re.search(r"₹\s*\d[\d.,]*\s*Cr", ui_text)
